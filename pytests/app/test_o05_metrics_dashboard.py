"""Comprehensive O-05 acceptance test suite: O-05-T01..T12, read-only Operator API, and CP-O1 span parity."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_socket
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from stackhand.app.api import create_app
from stackhand.app.config import build_client_config, build_stand_config
from stackhand.app.db import (
    create_schema,
    create_sqlite_engine,
    ensure_schema,
    is_readonly_sqlite_url,
    open_readonly_sqlite_engine,
)
from stackhand.app.journal import JournalStore
from stackhand.app.metrics import (
    compute_operator_overview,
    compute_operator_overview_from_bundle,
    compute_operator_overview_from_events,
    compute_sli_report,
    list_operator_requests,
)
from stackhand.app.replay import BuildIdentity, ManifestIdentity, export_observations_bundle
from stackhand.app.telemetry import TelemetryRecorder


def _set_observed_at_for_all(engine: Any, ts_override: str | None = None) -> None:
    """Align ``observed_at_utc`` with each event's ``ts`` (or a fixed UTC string) for deterministic window tests."""
    with engine.begin() as conn:
        if ts_override is not None:
            conn.execute(
                text("UPDATE journal_events SET observed_at_utc = :obs"),
                {"obs": ts_override},
            )
        else:
            conn.execute(text("UPDATE journal_events SET observed_at_utc = ts"))


def _make_manifest(run_id: str = "run-o05-test") -> ManifestIdentity:
    return ManifestIdentity(
        run_id=run_id,
        test_id="main/e2e/info/01-disk-usage",
        test_hash="a" * 64,
        variant="default",
        repeat=1,
        build=BuildIdentity(
            ollama_version="0.40.21",
            model_name="stackhand-qwen38-27b:q8",
            model_digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
            modelfile_hash="b" * 64,
            prompt_hashes={"orchestrator": "c" * 64, "local": "d" * 64},
            dataset_version="0.5",
            dataset_hash="e" * 64,
        ),
    )


class _ControllableClock:
    def __init__(self, start_ns: int = 10_000_000_000) -> None:
        self.now = start_ns

    def __call__(self) -> int:
        return self.now

    def advance_s(self, seconds: float) -> int:
        self.now += round(seconds * 1_000_000_000)
        return self.now


# ---------------------------------------------------------------------------
# O-05-T01: Control week (3/4, 2/3, 2 dedup dislikes) + empty week (None, None, 0)
# ---------------------------------------------------------------------------


def test_o05_t01_control_week_dedup_feedback_and_empty_week(tmp_path: Path) -> None:
    """O-05-T01: Control week 3/4 valid, 2/3 non-crash closures, 2 dedup dislikes; empty week -> None, None, 0."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t01.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client", series_id="week-t01")

        # Session 1 (stopped): 3 valid expected-tool replies + 1 text-instead-of-tool.
        store.open_session("s-1", mode="work", ts="2026-10-20T09:00:00Z")
        for idx in range(1, 4):
            store.record_model_finished(
                "s-1",
                role="local",
                turn_id=f"t-{idx}",
                model_call_id=f"mc-{idx}",
                attempt_no=1,
                status="ok",
                elapsed_ns=500_000_000,
                expected_tool=True,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                executed=True,
                ts=f"2026-10-20T09:0{idx}:00Z",
            )
        store.record_model_finished(
            "s-1",
            role="local",
            turn_id="t-4",
            model_call_id="mc-4",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=None,
            ts="2026-10-20T09:04:00Z",
        )
        store.record_tool_rejected(
            "s-1",
            reason="text_instead_of_tool",
            format_valid=False,
            fmt_json=False,
            fmt_schema=False,
            role="local",
            turn_id="t-4",
            model_call_id="mc-4",
            ts="2026-10-20T09:04:01Z",
        )
        m1, _ = store.record_message("s-1", speaker="assistant", text="Ответ 1", ts="2026-10-20T09:05:00Z")
        store.close_session("s-1", reason="stopped", ts="2026-10-20T09:06:00Z")

        # Deliver the same dislike twice -> must count ONCE!
        store.record_feedback("s-1", command_id="cmd-dup", message_id=m1, rating="down", ts="2026-10-20T09:07:00Z")
        store.record_feedback("s-1", command_id="cmd-dup", message_id=m1, rating="down", ts="2026-10-20T09:07:05Z")

        # Session 2 (answer_limit) + second dislike
        store.open_session("s-2", mode="work", ts="2026-10-21T10:00:00Z")
        m2, _ = store.record_message("s-2", speaker="assistant", text="Ответ 2", ts="2026-10-21T10:01:00Z")
        store.close_session("s-2", reason="answer_limit", ts="2026-10-21T10:02:00Z")
        store.record_feedback("s-2", command_id="cmd-2", message_id=m2, rating="down", ts="2026-10-21T10:03:00Z")

        # Session 3 (internal_error)
        store.open_session("s-3", mode="work", ts="2026-10-22T11:00:00Z")
        store.close_session("s-3", reason="internal_error", ts="2026-10-22T11:01:00Z")

        _set_observed_at_for_all(engine)

        # Verify explicit Connection snapshot support on BOTH compute_sli_report AND compute_operator_overview!
        with engine.connect() as conn, conn.begin():
            sli = compute_sli_report(
                conn,
                env="client",
                from_utc="2026-10-19T00:00:00Z",
                to_utc="2026-10-26T00:00:00Z",
                series_id="week-t01",
            )
            ov = compute_operator_overview(
                conn,
                env="client",
                from_utc="2026-10-19T00:00:00Z",
                to_utc="2026-10-26T00:00:00Z",
                series_id="week-t01",
            )

        assert sli.valid_pct == pytest.approx(75.0)
        assert sli.completed_pct == pytest.approx(200.0 / 3.0)
        assert sli.dislikes == 2

        assert ov.slis["format_valid_numerator"] == 3
        assert ov.slis["format_valid_denominator"] == 4
        assert ov.slis["format_valid_pct"] == pytest.approx(75.0)
        assert ov.slis["completed_numerator"] == 2
        assert ov.slis["completed_denominator"] == 3
        assert ov.slis["completed_without_internal_error_pct"] == pytest.approx(200.0 / 3.0)
        assert ov.slis["dislikes_count"] == 2
        assert ov.slis["dislikes_within_budget"] is True

        # Empty week: both percentages None, dislikes == 0.
        empty = compute_operator_overview(
            engine,
            env="client",
            from_utc="2026-11-02T00:00:00Z",
            to_utc="2026-11-09T00:00:00Z",
            series_id="week-t01",
        )
        assert empty.slis["format_valid_pct"] is None
        assert empty.slis["completed_without_internal_error_pct"] is None
        assert empty.slis["dislikes_count"] == 0
        assert empty.slis["format_valid_denominator"] == 0
        assert empty.slis["completed_denominator"] == 0
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T02: 1 session with 2 requests (10s w/ 4s wait + clarification, 30s)
# ---------------------------------------------------------------------------


def test_o05_t02_two_requests_in_one_session_monotonic_e2e_wait_and_minimal_filter(tmp_path: Path) -> None:
    """O-05-T02: 1 session, 2 tasks (10s w/ 4s wait & question; 30s) -> P50=20s, P95=29s, wait=4s, req1 excluded from minimal."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t02.sqlite'}")
    try:
        create_schema(engine)
        clock = _ControllableClock(100_000_000_000)
        store = JournalStore(engine, env="client", monotonic_ns_fn=clock)
        store.open_session("s-dual", mode="work", ts="2026-10-20T10:00:00Z")

        # Request 1: 10s monotonic total, 4s question wait (clarification -> NOT minimal path!)
        req1 = store.start_request(
            scope_kind="session",
            scope_id="s-dual",
            request_kind="work_prompt",
            request_id="req-1",
            ts="2026-10-20T10:00:01Z",
        )
        store.record_message("s-dual", speaker="user", text="Проверь сервер", parent_context=req1.telemetry_parent)
        clock.advance_s(2.0)
        store.record_question(
            "s-dual",
            wait_id="w-clarify",
            text="Какой сервер?",
            options=["web-01", "srv-1c"],
            parent_context=req1.telemetry_parent,
        )
        store.record_wait_started(req1.request_id, wait_id="w-clarify", wait_kind="question")
        clock.advance_s(4.0)
        store.record_wait_resolved(req1.request_id, wait_id="w-clarify")
        # Even if req1 has 1 agent run, 1 handle read, 4 model calls, the question/wait disqualifies minimal path!
        store.record_agent_started("s-dual", run_id="r-1", parent_call_id="d-1", server_id="srv-1", task="disk", parent_context=req1.telemetry_parent)
        store.record_tool_finished(
            "s-dual",
            call_id="h-1",
            name="host.volumes_usage",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T10:00:05Z", "warnings": [], "truncated": False},
            run_id="r-1",
            parent_context=req1.telemetry_parent,
        )
        for k in range(1, 5):
            store.record_model_finished(
                "s-dual",
                role="local",
                turn_id=f"t1-{k}",
                model_call_id=f"mc1-{k}",
                attempt_no=1,
                status="ok",
                elapsed_ns=500_000_000,
                expected_tool=True,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                parent_context=req1.telemetry_parent,
            )
        clock.advance_s(4.0)  # total req1 = 2 + 4 + 4 = 10.0s
        store.finish_request(req1.request_id, outcome="answered")
        store.record_minimal_e2e_measurement(request_id=req1.request_id, minimal_e2e_ns=10_000_000_000)

        # Request 2 in the SAME session: 30s monotonic total, 0 wait, qualifies for minimal path (1 agent, 1 handle, 4 calls)
        clock.advance_s(5.0)
        req2 = store.start_request(
            scope_kind="session",
            scope_id="s-dual",
            request_kind="work_prompt",
            request_id="req-2",
            ts="2026-10-20T10:01:00Z",
        )
        store.record_agent_started("s-dual", run_id="r-2", parent_call_id="d-2", server_id="srv-1", task="disk", parent_context=req2.telemetry_parent)
        store.record_tool_finished(
            "s-dual",
            call_id="h-2",
            name="host.volumes_usage",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T10:01:05Z", "warnings": [], "truncated": False},
            run_id="r-2",
            parent_context=req2.telemetry_parent,
        )
        for k in range(1, 5):
            store.record_model_finished(
                "s-dual",
                role="local",
                turn_id=f"t2-{k}",
                model_call_id=f"mc2-{k}",
                attempt_no=1,
                status="ok",
                elapsed_ns=500_000_000,
                expected_tool=True,
                format_valid=True,
                fmt_json=True,
                fmt_schema=True,
                parent_context=req2.telemetry_parent,
            )
        clock.advance_s(30.0)
        store.finish_request(req2.request_id, outcome="answered")
        store.record_minimal_e2e_measurement(request_id=req2.request_id, minimal_e2e_ns=30_000_000_000)

        ov = compute_operator_overview(engine, env="client")
        assert ov.sessions_summary["completed_tasks_count"] == 2
        assert ov.latencies["task_e2e"]["sample_size"] == 2
        assert ov.latencies["task_e2e"]["p50_s"] == pytest.approx(20.0)
        assert ov.latencies["task_e2e"]["p95_s"] == pytest.approx(29.0)
        assert ov.latencies["wait_summary"]["tasks_with_wait"] == 1
        assert ov.latencies["wait_summary"]["total_wait_s"] == pytest.approx(4.0)
        assert ov.latencies["wait_summary"]["max_wait_s"] == pytest.approx(4.0)

        # Request 1 is EXCLUDED from minimal path because it had a clarification question & 4s wait!
        by_req = {r.request_id: r for r in ov.requests}
        assert by_req["req-1"].wait_ms == pytest.approx(4000.0)
        assert by_req["req-1"].minimal_path_eligible is False
        assert by_req["req-2"].minimal_path_eligible is True
        assert ov.latencies["minimal_path"]["eligible_tasks"] == 1
        assert ov.latencies["minimal_path"]["p95_s"] == pytest.approx(30.0)
        assert ov.latencies["minimal_path"]["within_budget"] is True
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T03: Network retry + wrong arg type + plain text instead of tool call
# ---------------------------------------------------------------------------


def test_o05_t03_network_retry_schema_error_and_text_instead_of_tool(tmp_path: Path) -> None:
    """O-05-T03: 2 turns, 2 logical calls, 3 physical sends, 1 retry, fmt_json fail 1/2, fmt_schema fail 2/2, 0 execs."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t03.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-t03", mode="work")
        req = store.start_request(scope_kind="session", scope_id="s-t03", request_kind="work_prompt", request_id="req-t03")

        # Turn 1: network error -> retry -> ok reply with wrong arg type (fmt_json=True, fmt_schema=False)
        store.record_turn_started("session", "s-t03", role="local", turn_id="turn-1", parent_context=req.telemetry_parent)
        store.record_model_started("s-t03", role="local", turn_id="turn-1", model_call_id="mc-1", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished("s-t03", role="local", turn_id="turn-1", model_call_id="mc-1", attempt_no=1, status="network", elapsed_ns=300_000_000, expected_tool=True, parent_context=req.telemetry_parent)
        store.record_model_started("s-t03", role="local", turn_id="turn-1", model_call_id="mc-1", attempt_no=2, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished("s-t03", role="local", turn_id="turn-1", model_call_id="mc-1", attempt_no=2, status="ok", elapsed_ns=400_000_000, expected_tool=True, format_valid=None, parent_context=req.telemetry_parent)
        store.record_tool_rejected(
            "s-t03",
            call_id="c-bad-arg",
            name="host.now_resources",
            args={"threshold": "wrong_type"},
            reason="invalid_args",
            format_valid=False,
            fmt_json=True,
            fmt_schema=False,
            role="local",
            turn_id="turn-1",
            model_call_id="mc-1",
            parent_context=req.telemetry_parent,
        )
        store.record_turn_finished("session", "s-t03", role="local", turn_id="turn-1", outcome="rejected", parent_context=req.telemetry_parent)

        # Turn 2: plain text instead of tool call (fmt_json=False AND fmt_schema=False)
        store.record_turn_started("session", "s-t03", role="local", turn_id="turn-2", parent_context=req.telemetry_parent)
        store.record_model_started("s-t03", role="local", turn_id="turn-2", model_call_id="mc-2", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished("s-t03", role="local", turn_id="turn-2", model_call_id="mc-2", attempt_no=1, status="ok", elapsed_ns=500_000_000, expected_tool=True, format_valid=None, parent_context=req.telemetry_parent)
        store.record_tool_rejected(
            "s-t03",
            reason="text_instead_of_tool",
            format_valid=False,
            fmt_json=False,
            fmt_schema=False,
            role="local",
            turn_id="turn-2",
            model_call_id="mc-2",
            parent_context=req.telemetry_parent,
        )
        store.record_turn_finished("session", "s-t03", role="local", turn_id="turn-2", outcome="rejected", parent_context=req.telemetry_parent)
        store.finish_request(req.request_id, outcome="model_limit")

        ov = compute_operator_overview(engine, env="eval")
        assert ov.steps["sample_size"] == 1
        assert ov.steps["max"] == 2
        assert ov.attempts_and_ttft["logical_calls"] == 2
        assert ov.attempts_and_ttft["physical_sends"] == 3
        assert ov.attempts_and_ttft["retries"] == 1
        assert ov.attempts_and_ttft["transport_errors"] == 1
        assert ov.format_breakdown["denominator"] == 2
        assert ov.format_breakdown["format_valid_count"] == 0
        assert ov.format_breakdown["fmt_json_fail_count"] == 1
        assert ov.format_breakdown["fmt_json_fail_pct"] == pytest.approx(50.0)
        assert ov.format_breakdown["fmt_schema_fail_count"] == 2
        assert ov.format_breakdown["fmt_schema_fail_pct"] == pytest.approx(100.0)
        assert ov.tools["finished_executed"] == 0
        assert ov.tools["rejected"] == 2
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T04: TTFT 100ms, 300ms + 3rd missing 2nd mark; then remove all marks
# ---------------------------------------------------------------------------


def test_o05_t04_ttft_percentiles_coverage_and_no_latency_fallback(tmp_path: Path) -> None:
    """O-05-T04: 100ms & 300ms out of 3 sends -> P50=200ms, P95=290ms, coverage 2/3; removing all -> None, 0/3."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t04.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-ttft", mode="work")
        req = store.start_request(scope_kind="session", scope_id="s-ttft", request_kind="work_prompt", request_id="req-ttft")

        # Send 1: 100ms TTFT, 2000ms full elapsed_ns
        store.record_model_started("s-ttft", role="local", turn_id="t-1", model_call_id="mc-1", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished(
            "s-ttft",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=2_000_000_000,
            prompt_eval_duration=900_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={"ttft_ns": 100_000_000},
            parent_context=req.telemetry_parent,
        )

        # Send 2: 300ms TTFT, 3000ms full elapsed_ns
        store.record_model_started("s-ttft", role="local", turn_id="t-2", model_call_id="mc-2", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished(
            "s-ttft",
            role="local",
            turn_id="t-2",
            model_call_id="mc-2",
            attempt_no=1,
            status="ok",
            elapsed_ns=3_000_000_000,
            prompt_eval_duration=1_200_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={"ttft_ns": 300_000_000},
            parent_context=req.telemetry_parent,
        )

        # Send 3: missing 2nd TTFT mark (ONLY start mark + elapsed_ns + prompt_eval_duration!)
        store.record_model_started("s-ttft", role="local", turn_id="t-3", model_call_id="mc-3", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished(
            "s-ttft",
            role="local",
            turn_id="t-3",
            model_call_id="mc-3",
            attempt_no=1,
            status="ok",
            elapsed_ns=5_000_000_000,
            prompt_eval_duration=1_500_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={"ttft_ns": None, "ttft_missing_reason": "first_token_mark_missing"},
            parent_context=req.telemetry_parent,
        )
        store.finish_request(req.request_id, outcome="answered")

        ov = compute_operator_overview(engine, env="eval")
        ttft = ov.attempts_and_ttft["ttft"]
        assert ttft["p50_ms"] == pytest.approx(200.0)
        assert ttft["p95_ms"] == pytest.approx(290.0)
        assert ttft["measured_attempts"] == 2
        assert ttft["denominator_attempts"] == 3
        assert ttft["coverage_label"] == "2/3"
        assert ttft["missing_reasons"]["first_token_mark_missing"] == 1

        # Remove ALL TTFT marks -> P50 and P95 MUST be None (NEVER substituting elapsed_ns / prompt_eval_duration!)
        with engine.begin() as conn:
            rows = conn.execute(
                text("SELECT event_id, payload FROM journal_events WHERE kind = 'model.finished'")
            ).all()
            for eid, raw_p in rows:
                p = json.loads(str(raw_p))
                p["ttft_ns"] = None
                p["ttft_missing_reason"] = "both_marks_missing"
                conn.execute(
                    text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                    {"p": json.dumps(p), "eid": eid},
                )

        ov_none = compute_operator_overview(engine, env="eval")
        ttft_none = ov_none.attempts_and_ttft["ttft"]
        assert ttft_none["p50_ms"] is None
        assert ttft_none["p95_ms"] is None
        assert ttft_none["measured_attempts"] == 0
        assert ttft_none["denominator_attempts"] == 3
        assert ttft_none["coverage_label"] == "0/3"
        assert any(g.code == "ttft_unavailable" for g in ov_none.gaps)
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T05: 2 handle returns (1 infra), 1 quota reject, 1 interrupted delegate
# ---------------------------------------------------------------------------


def test_o05_t05_tool_error_rate_quota_rejection_and_interrupted_delegate(tmp_path: Path) -> None:
    """O-05-T05: Handle error rate 1/2, quota reject separate, O-03-T11 interrupted delegate without finish/escalation."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t05.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-t05", mode="work")
        req = store.start_request(scope_kind="session", scope_id="s-t05", request_kind="work_prompt", request_id="req-t05")

        # Parent delegate started & later interrupted by model_limit (O-03-T11): NO tool.finished!
        store.record_tool_started(
            "s-t05",
            call_id="del-1",
            name="delegate",
            args={"server-name": "web-01", "prompt": "check"},
            role="orchestrator",
            turn_id="t-orch",
            tool_class="delegate",
            parent_context=req.telemetry_parent,
        )
        store.record_agent_started(
            "s-t05",
            run_id="run-1",
            parent_call_id="del-1",
            server_id="srv-web",
            task="check",
            parent_context=req.telemetry_parent,
        )

        # Handle 1: ok
        store.record_tool_started("s-t05", call_id="h-ok", name="host.now_resources", args={}, role="local", run_id="run-1", tool_class="handle_b", parent_context=req.telemetry_parent)
        store.record_tool_finished(
            "s-t05",
            call_id="h-ok",
            name="host.now_resources",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T10:00:00Z", "warnings": [], "truncated": False},
            role="local",
            run_id="run-1",
            tool_class="handle_b",
            parent_context=req.telemetry_parent,
        )

        # Handle 2: infra error
        store.record_tool_started("s-t05", call_id="h-err", name="host.volumes_usage", args={}, role="local", run_id="run-1", tool_class="handle_a", parent_context=req.telemetry_parent)
        store.record_tool_finished(
            "s-t05",
            call_id="h-err",
            name="host.volumes_usage",
            args={},
            outcome="error",
            error={"code": "infra", "subcode": "timeout", "comment": "SSH timeout", "example": "Retry"},
            role="local",
            run_id="run-1",
            tool_class="handle_a",
            parent_context=req.telemetry_parent,
        )

        # Quota rejection
        store.record_tool_rejected(
            "s-t05",
            call_id="h-quota",
            name="host.now_resources",
            args={},
            reason="limit",
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            used=20,
            limit=20,
            role="local",
            run_id="run-1",
            tool_class="handle_b",
            parent_context=req.telemetry_parent,
        )

        # Session closed by model_limit -> child agent closed (NOT escalated!), delegate interrupted!
        store.record_agent_finished(
            "s-t05",
            run_id="run-1",
            parent_call_id="del-1",
            outcome="closed",
            close_reason="model_limit",
            parent_context=req.telemetry_parent,
        )
        store.close_session("s-t05", reason="model_limit")
        store.finish_request(req.request_id, outcome="model_limit", close_reason="model_limit")

        ov = compute_operator_overview(engine, env="eval")
        tools = ov.tools
        assert tools["handles_summary"]["finished_executed"] == 2
        assert tools["handles_summary"]["errors"] == 1
        assert tools["handles_summary"]["error_rate_pct"] == pytest.approx(50.0)
        assert tools["rejected"] == 1
        assert tools["rejected_by_reason"] == {"limit": 1}
        assert tools["interrupted"] == 1
        assert tools["delegations_interrupted"] == 1
        assert tools["delegations_finished"] == 0
        assert tools["lost"] == 0
        assert tools["errors_by_code_subcode"] == [{"code": "infra", "subcode": "timeout", "count": 1}]
        # Interrupted delegate MUST NOT count as escalation!
        assert ov.escalations_and_outcomes["escalation_count"] == 0
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T06: 2 escalations in task 1 + reject; task 2 answered; separate add deny
# ---------------------------------------------------------------------------


def test_o05_t06_escalations_work_rejects_and_separate_add_deny_denominator(tmp_path: Path) -> None:
    """O-05-T06: Task 1 has 2 escalations + reject; task 2 answered; add deny on its own denominator."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t06.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")

        # Work task 1: 2 agent runs with escalation + final reject
        store.open_session("s-w1", mode="work")
        r1 = store.start_request(scope_kind="session", scope_id="s-w1", request_kind="work_prompt", request_id="req-w1")
        store.record_agent_started("s-w1", run_id="run-a", parent_call_id="del-a", server_id="srv-1", task="t1", parent_context=r1.telemetry_parent)
        store.record_agent_finished(
            "s-w1",
            run_id="run-a",
            parent_call_id="del-a",
            outcome="escalate",
            escalation_kind="infra",
            result={"action": "escalate", "kind": "infra", "text": "SSH down"},
            parent_context=r1.telemetry_parent,
        )
        # Delegate return MUST NOT double-count the escalation!
        store.record_tool_finished(
            "s-w1",
            call_id="del-a",
            name="delegate",
            args={"server-name": "srv-1"},
            outcome="ok",
            result={"action": "escalate", "kind": "infra"},
            tool_class="delegate",
            parent_context=r1.telemetry_parent,
        )
        store.record_agent_started("s-w1", run_id="run-b", parent_call_id="del-b", server_id="srv-2", task="t2", parent_context=r1.telemetry_parent)
        store.record_agent_finished(
            "s-w1",
            run_id="run-b",
            parent_call_id="del-b",
            outcome="escalate",
            escalation_kind="wrong_addressee",
            result={"action": "escalate", "kind": "wrong_addressee", "text": "No docker tag"},
            parent_context=r1.telemetry_parent,
        )
        # Clarifying question MUST NOT add escalation!
        store.record_question("s-w1", wait_id="w-q", text="Уточните", options=[], parent_context=r1.telemetry_parent)
        store.finish_request(r1.request_id, outcome="rejected")

        # Work task 2: normal answered
        store.open_session("s-w2", mode="work")
        r2 = store.start_request(scope_kind="session", scope_id="s-w2", request_kind="work_prompt", request_id="req-w2")
        store.record_agent_started("s-w2", run_id="run-c", parent_call_id="del-c", server_id="srv-1", task="t3", parent_context=r2.telemetry_parent)
        store.record_agent_finished(
            "s-w2",
            run_id="run-c",
            parent_call_id="del-c",
            outcome="answer",
            result={"action": "answer", "text": "OK"},
            parent_context=r2.telemetry_parent,
        )
        store.finish_request(r2.request_id, outcome="answered")

        # Separate add session: deny
        store.open_session("s-add1", mode="add")
        ra = store.start_request(scope_kind="session", scope_id="s-add1", request_kind="add_session", request_id="req-add1")
        store.record_add_step(
            scope_kind="session",
            scope_id="s-add1",
            step="curator_card",
            outcome="deny",
            details={"reason": "unsupported_tag_change"},
            parent_context=ra.telemetry_parent,
        )
        store.close_session("s-add1", reason="deny")
        store.finish_request(ra.request_id, outcome="deny", close_reason="deny")

        ov = compute_operator_overview(engine, env="eval")
        eo = ov.escalations_and_outcomes
        assert eo["resolved_work_tasks"] == 2
        assert eo["escalation_count"] == 2
        assert eo["work_tasks_with_escalation"] == 1
        assert eo["work_escalation_task_share"] == pytest.approx(0.5)
        assert eo["escalations_by_kind"] == {"infra": 1, "wrong_addressee": 1}
        assert eo["work_reject_count"] == 1
        assert eo["work_reject_share"] == pytest.approx(0.5)
        assert eo["resolved_add_tasks"] == 1
        assert eo["add_deny_count"] == 1
        assert eo["add_deny_share"] == pytest.approx(1.0)
        assert eo["add_deny_reasons"] == {"unsupported_tag_change": 1}
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T07: Tasks with 1, 2, 9 turns + duplicate redelivery -> mean=4.0, P95=8.3, max=9
# ---------------------------------------------------------------------------


def test_o05_t07_steps_distribution_redelivery_dedup_and_p95_tail_exemplar(tmp_path: Path) -> None:
    """O-05-T07: Tasks with 1, 2, 9 turns + duplicate redelivery -> mean=4.0, P95=8.3, max=9, tail exemplar=9-turn task."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t07.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        trace_by_turns: dict[int, str] = {}

        for turn_count in (1, 2, 9):
            sid = f"s-steps-{turn_count}"
            store.open_session(sid, mode="work")
            req = store.start_request(
                scope_kind="session",
                scope_id=sid,
                request_kind="work_prompt",
                request_id=f"req-steps-{turn_count}",
            )
            trace_by_turns[turn_count] = req.trace_id
            for idx in range(1, turn_count + 1):
                role = "orchestrator" if idx in (1, turn_count) and turn_count > 1 else "local"
                run_id = "run-long" if role == "local" else None
                evt_id = f"evt-turn-{turn_count}-{idx}"
                mono_ts = 10_000_000 + turn_count * 1000 + idx
                pos1 = store.record_turn_started(
                    "session",
                    sid,
                    role=role,
                    turn_id=f"turn-{idx}",
                    run_id=run_id,
                    started_mono_ns=mono_ts,
                    event_id=evt_id,
                    parent_context=req.telemetry_parent,
                )
                # Duplicate redelivery of the exact same turn.started event_id -> idempotent!
                pos2 = store.record_turn_started(
                    "session",
                    sid,
                    role=role,
                    turn_id=f"turn-{idx}",
                    run_id=run_id,
                    started_mono_ns=mono_ts,
                    event_id=evt_id,
                    parent_context=req.telemetry_parent,
                )
                assert pos2.deduplicated is True
                assert pos2.event_id == pos1.event_id
                if turn_count == 9 and idx == 1:
                    # Also deliver a duplicate turn.started with a distinct event_id for the same logical turn!
                    store.record_turn_started(
                        "session",
                        sid,
                        role=role,
                        turn_id=f"turn-{idx}",
                        run_id=run_id,
                        started_mono_ns=mono_ts + 1,
                        event_id=f"{evt_id}-dup-key",
                        parent_context=req.telemetry_parent,
                    )
                store.record_turn_finished(
                    "session",
                    sid,
                    role=role,
                    turn_id=f"turn-{idx}",
                    run_id=run_id,
                    outcome="ok",
                    parent_context=req.telemetry_parent,
                )
            store.finish_request(req.request_id, outcome="answered")

        ov = compute_operator_overview(engine, env="eval")
        assert ov.steps["sample_size"] == 3
        assert ov.steps["mean"] == pytest.approx(4.0)
        assert ov.steps["p50"] == pytest.approx(2.0)
        assert ov.steps["p95"] == pytest.approx(8.3)
        assert ov.steps["max"] == 9
        assert [b["steps"] for b in ov.steps["distribution"]] == [1, 2, 9]
        assert len(ov.steps["tail_exemplars"]) == 1
        assert ov.steps["tail_exemplars"][0]["trace_id"] == trace_by_turns[9]
        assert ov.steps["tail_exemplars"][0]["steps"] == 9

        # Also verify pure-function redelivery dedup when duplicate events appear in a raw list!
        with engine.connect() as conn:
            raw_evs = [dict(r) for r in conn.execute(text("SELECT * FROM journal_events")).mappings().all()]
            raw_reqs = [dict(r) for r in conn.execute(text("SELECT * FROM request_records")).mappings().all()]
        dup_ov = compute_operator_overview_from_events(raw_evs + raw_evs, request_records=raw_reqs, env="eval")
        assert dup_ov.duplicate_events_collapsed == len(raw_evs)
        assert dup_ov.steps["mean"] == pytest.approx(4.0)
        assert dup_ov.steps["p95"] == pytest.approx(8.3)
        assert dup_ov.steps["max"] == 9
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T08: 12s + 24s GPU @ $0.50/h + 36s on session.closed -> $0.005 (no double count!)
#           + Task 2 missing GPU -> None, mean coverage 1/2, SQLite == Bundle
# ---------------------------------------------------------------------------


def test_o05_t08_single_source_gpu_cost_no_double_count_and_partial_coverage(tmp_path: Path) -> None:
    """O-05-T08: 12s + 24s = 36s @ $0.50/h -> $0.005 (not $0.010!), Task 2 missing -> 1/2 coverage, SQLite == bundle."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t08.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")

        # Task 1: 12s + 24s on attempts AND 36s duplicated on session.closed (plus util_weighted noise!)
        store.open_session("s-gpu1", mode="work")
        r1 = store.start_request(scope_kind="session", scope_id="s-gpu1", request_kind="work_prompt", request_id="req-gpu1")
        store.record_model_started("s-gpu1", role="local", turn_id="t-1", model_call_id="mc-1", attempt_no=1, model_input={}, sent_http_json={}, parent_context=r1.telemetry_parent)
        store.record_model_finished(
            "s-gpu1",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=15_000_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={
                "active_gpu_time_ns": 12_000_000_000,
                "util_weighted_gpu_time_ns": 9_000_000_000,
                "gpu_complete": True,
            },
            parent_context=r1.telemetry_parent,
        )
        store.record_model_started("s-gpu1", role="local", turn_id="t-2", model_call_id="mc-2", attempt_no=1, model_input={}, sent_http_json={}, parent_context=r1.telemetry_parent)
        store.record_model_finished(
            "s-gpu1",
            role="local",
            turn_id="t-2",
            model_call_id="mc-2",
            attempt_no=1,
            status="ok",
            elapsed_ns=26_000_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={
                "active_gpu_time_ns": 24_000_000_000,
                "util_weighted_gpu_time_ns": 18_000_000_000,
                "gpu_complete": True,
            },
            parent_context=r1.telemetry_parent,
        )
        store.close_session("s-gpu1", reason="stopped")
        # Inject duplicate 36s total into session.closed payload (testing single-source rule 05.6!)
        with engine.begin() as conn:
            row = conn.execute(
                text("SELECT event_id, payload FROM journal_events WHERE scope_id = 's-gpu1' AND kind = 'session.closed'")
            ).one()
            cp = json.loads(str(row[1]))
            cp["gpu_time_ns"] = 36_000_000_000
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {"p": json.dumps(cp), "eid": row[0]},
            )
        store.finish_request(r1.request_id, outcome="answered")

        # Task 2: missing GPU measurement (gpu_complete=False / gpu_ns=None)
        store.open_session("s-gpu2", mode="work")
        r2 = store.start_request(scope_kind="session", scope_id="s-gpu2", request_kind="work_prompt", request_id="req-gpu2")
        store.record_model_started("s-gpu2", role="local", turn_id="t-1", model_call_id="mc-3", attempt_no=1, model_input={}, sent_http_json={}, parent_context=r2.telemetry_parent)
        store.record_model_finished(
            "s-gpu2",
            role="local",
            turn_id="t-1",
            model_call_id="mc-3",
            attempt_no=1,
            status="ok",
            elapsed_ns=20_000_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={"active_gpu_time_ns": 10_000_000_000, "gpu_complete": False},
            parent_context=r2.telemetry_parent,
        )
        store.close_session("s-gpu2", reason="stopped")
        store.finish_request(r2.request_id, outcome="answered")

        bundle_dir = tmp_path / "bundle_t08"
        export_observations_bundle(
            store,
            scope_keys=[("session", "s-gpu1"), ("session", "s-gpu2")],
            manifest=_make_manifest("run-t08"),
            output_dir=bundle_dir,
        )

        ov_sql = compute_operator_overview(engine, env="eval", gpu_hourly_rate_usd=0.50)
        ov_bundle = compute_operator_overview_from_bundle(bundle_dir, env="eval", gpu_hourly_rate_usd=0.50)

        assert ov_sql.to_comparable_dict() == ov_bundle.to_comparable_dict()

        by_req = {r.request_id: r for r in ov_sql.requests}
        assert by_req["req-gpu1"].gpu_seconds == pytest.approx(36.0)
        assert by_req["req-gpu1"].gpu_cost_usd == pytest.approx(0.005)
        assert by_req["req-gpu1"].gpu_complete is True

        assert by_req["req-gpu2"].gpu_seconds is None
        assert by_req["req-gpu2"].gpu_cost_usd is None
        assert by_req["req-gpu2"].gpu_complete is False

        gc = ov_sql.gpu_and_cost
        assert gc["total_cost_usd"] is None
        assert gc["measured_gpu_seconds_lower_bound"] == pytest.approx(36.0)
        assert gc["measured_cost_usd_lower_bound"] == pytest.approx(0.005)
        assert gc["fully_measured_tasks"] == 1
        assert gc["total_gpu_tasks"] == 2
        assert gc["task_coverage_label"] == "1/2"
        assert gc["mean_task_cost_usd"] == pytest.approx(0.005)
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T09: Half-open UTC, 2 series, scenario ts invariance, legacy UTC vs unconfirmed,
#           O-03-T05 mixed inspection & replay contamination exclusion
# ---------------------------------------------------------------------------


def test_o05_t09_utc_half_open_scenario_clock_invariance_legacy_and_contamination(tmp_path: Path) -> None:
    """O-05-T09: [from, to), scenario ts shift invariance, legacy UTC vs unconfirmed gap, mixed O-03-T05 & replay."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t09.sqlite'}")
    try:
        create_schema(engine)
        clock = _ControllableClock(500_000_000_000)
        store = JournalStore(engine, env="eval", monotonic_ns_fn=clock)

        from_utc = "2026-10-20T00:00:00Z"
        to_utc = "2026-10-21T00:00:00Z"

        # 1. Start-boundary task in series-A with scenario_clock ts far outside window!
        store.open_session("s-a-in", mode="work", series_id="series-A", ts="2026-01-01T00:00:00Z", clock_source="scenario_clock")
        ra_in = store.start_request(scope_kind="session", scope_id="s-a-in", request_kind="work_prompt", request_id="req-a-in", series_id="series-A", ts="2026-01-01T00:00:01Z", clock_source="scenario_clock")
        store.record_model_finished("s-a-in", role="local", turn_id="t1", model_call_id="mc-a1", attempt_no=1, status="ok", elapsed_ns=1_000_000_000, expected_tool=True, format_valid=True, fmt_json=True, fmt_schema=True, series_id="series-A", ts="2026-01-01T00:00:02Z", clock_source="scenario_clock", parent_context=ra_in.telemetry_parent)
        clock.advance_s(12.0)
        store.finish_request(ra_in.request_id, outcome="answered", ts="2026-01-01T00:00:03Z", clock_source="scenario_clock")
        store.close_session("s-a-in", reason="stopped", series_id="series-A", ts="2026-01-01T00:00:04Z", clock_source="scenario_clock")

        # 2. Exact end-boundary task in series-A (observed_at_utc == to_utc -> EXCLUDED!)
        store.open_session("s-a-end", mode="work", series_id="series-A")
        ra_end = store.start_request(scope_kind="session", scope_id="s-a-end", request_kind="work_prompt", request_id="req-a-end", series_id="series-A")
        store.finish_request(ra_end.request_id, outcome="answered")
        store.close_session("s-a-end", reason="internal_error", series_id="series-A")

        # 3. Second synthetic series (series-B) inside window
        store.open_session("s-b-in", mode="work", series_id="series-B")
        rb_in = store.start_request(scope_kind="session", scope_id="s-b-in", request_kind="work_prompt", request_id="req-b-in", series_id="series-B")
        store.finish_request(rb_in.request_id, outcome="answered")

        # 4. Mixed O-03-T05 inspection (1 fixture read + 1 live read) in series-A!
        store.open_session("s-mixed-insp", mode="add", series_id="series-A")
        r_mix = store.start_request(scope_kind="session", scope_id="s-mixed-insp", request_kind="add_session", request_id="req-mixed-insp", series_id="series-A")
        store.record_tool_finished(
            "s-mixed-insp",
            call_id="insp-fix",
            name="insp.volumes",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T12:00:00Z", "warnings": [], "truncated": False},
            role="inspector",
            tool_class="handle_insp",
            is_fixture=True,
            fixture_ref="o03-t05-fixture",
            series_id="series-A",
            parent_context=r_mix.telemetry_parent,
        )
        store.record_tool_finished(
            "s-mixed-insp",
            call_id="insp-live",
            name="insp.os_info",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T12:00:01Z", "warnings": [], "truncated": False},
            role="inspector",
            tool_class="handle_insp",
            is_fixture=False,
            series_id="series-A",
            parent_context=r_mix.telemetry_parent,
        )
        store.close_session("s-mixed-insp", reason="added", series_id="series-A")
        store.finish_request(r_mix.request_id, outcome="added", close_reason="added")

        # 5. Replay task in series-A (excluded from product and eval aggregates!)
        store.open_session("s-replay", mode="work", series_id="series-A")
        r_rep = store.start_request(scope_kind="session", scope_id="s-replay", request_kind="replay", request_id="req-replay", series_id="series-A")
        store.finish_request(r_rep.request_id, outcome="answered")

        # Pin exact observed_at_utc values for half-open boundary test
        with engine.begin() as conn:
            conn.execute(text("UPDATE journal_events SET observed_at_utc = '2026-10-20T00:00:00.000000Z' WHERE scope_id = 's-a-in'"))
            conn.execute(text("UPDATE request_records SET started_at_utc = '2026-10-20T00:00:00.000000Z', ended_at_utc = '2026-10-20T00:00:00.000000Z' WHERE request_id = 'req-a-in'"))
            conn.execute(text("UPDATE journal_events SET observed_at_utc = '2026-10-21T00:00:00.000000Z' WHERE scope_id = 's-a-end'"))
            conn.execute(text("UPDATE request_records SET started_at_utc = '2026-10-21T00:00:00.000000Z', ended_at_utc = '2026-10-21T00:00:00.000000Z' WHERE request_id = 'req-a-end'"))
            conn.execute(text("UPDATE journal_events SET observed_at_utc = '2026-10-20T12:00:00.000000Z' WHERE scope_id IN ('s-b-in', 's-mixed-insp', 's-replay')"))
            conn.execute(text("UPDATE request_records SET started_at_utc = '2026-10-20T12:00:00.000000Z', ended_at_utc = '2026-10-20T12:00:00.000000Z' WHERE request_id IN ('req-b-in', 'req-mixed-insp', 'req-replay')"))

        # Product mode (`include_eval_mixed=False`): ONLY s-a-in enters series-A! Mixed inspection & replay excluded ENTIRELY!
        ov_prod = compute_operator_overview(engine, env="eval", from_utc=from_utc, to_utc=to_utc, series_id="series-A", include_eval_mixed=False)
        assert [r.request_id for r in ov_prod.requests] == ["req-a-in"]
        assert ov_prod.slis["completed_without_internal_error_pct"] == pytest.approx(100.0)
        assert ov_prod.slis["completed_denominator"] == 1
        assert ov_prod.latencies["task_e2e"]["p50_s"] == pytest.approx(12.0)
        assert ov_prod.sessions_summary["excluded_contaminated_tasks"] == 2  # mixed + replay
        assert ov_prod.sessions_summary["excluded_contaminated_sessions"] == 2
        assert ov_prod.tools["finished_executed"] == 0  # EVEN the live read inside s-mixed-insp is excluded!

        # Shift scenario `ts` by +365 days while keeping observed_at_utc & duration_ns fixed -> 100% INVARIANT!
        with engine.begin() as conn:
            conn.execute(text("UPDATE journal_events SET ts = '2027-06-15T12:00:00.000000Z' WHERE scope_id = 's-a-in'"))
        ov_shifted = compute_operator_overview(engine, env="eval", from_utc=from_utc, to_utc=to_utc, series_id="series-A", include_eval_mixed=False)
        assert ov_shifted.to_comparable_dict() == ov_prod.to_comparable_dict()

        # Eval mode (`include_eval_mixed=True`): mixed O-03-T05 inspection IS visible with both reads & exact is_fixture flags, while replay stays excluded!
        ov_eval = compute_operator_overview(engine, env="eval", from_utc=from_utc, to_utc=to_utc, series_id="series-A", include_eval_mixed=True)
        assert sorted(r.request_id for r in ov_eval.requests) == ["req-a-in", "req-mixed-insp"]
        mixed_row = next(r for r in ov_eval.requests if r.request_id == "req-mixed-insp")
        assert mixed_row.is_contaminated is True
        assert mixed_row.has_fixture_events is True
        prov = {p["call_id"]: p["is_fixture"] for p in mixed_row.tool_provenance}
        assert prov == {"insp-fix": True, "insp-live": False}

        # Legacy v1 real UTC vs legacy v1 unconfirmed clock (scenario_clock / legacy_unknown without observed_at_utc)
        legacy_events = [
            {
                "event_id": "leg-ok-1",
                "schema_version": 1,
                "env": "client",
                "scope_kind": "session",
                "scope_id": "s-leg-ok",
                "seq": 1,
                "ts": "2026-10-20T05:00:00.000000Z",
                "observed_at_utc": None,
                "clock_source": "wall_utc",
                "kind": "model.finished",
                "model_call_id": "mc-leg-1",
                "attempt_no": 1,
                "payload": {"status": "ok", "expected_tool": True, "format_valid": True, "elapsed_ns": 1_000_000_000},
            },
            {
                "event_id": "leg-bad-clock",
                "schema_version": 1,
                "env": "client",
                "scope_kind": "session",
                "scope_id": "s-leg-bad",
                "seq": 1,
                "ts": "2026-10-20T06:00:00.000000Z",
                "observed_at_utc": None,
                "clock_source": "legacy_unknown",
                "kind": "model.finished",
                "model_call_id": "mc-leg-2",
                "attempt_no": 1,
                "payload": {"status": "ok", "expected_tool": True, "format_valid": False, "elapsed_ns": 1_000_000_000},
            },
        ]
        ov_leg = compute_operator_overview_from_events(
            legacy_events,
            env="client",
            from_utc=from_utc,
            to_utc=to_utc,
        )
        assert ov_leg.slis["format_valid_numerator"] == 1
        assert ov_leg.slis["format_valid_denominator"] == 1
        assert ov_leg.slis["format_valid_pct"] == pytest.approx(100.0)
        assert ov_leg.format_breakdown["fmt_json_fail_pct"] is None
        assert any(g.code == "unconfirmed_utc_timestamp" for g in ov_leg.gaps)
        assert any(g.code == "legacy_v1_no_split_format" for g in ov_leg.gaps)
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T10: mode=ro SQLite (no WAL/schema writes), consistent WAL snapshot across 2nd conn,
#           Phoenix unreachable graceful fallback, 01c proxy/headers, client zero network,
#           zero secret/PII leakage, SPA /operator route
# ---------------------------------------------------------------------------


async def test_o05_t10_readonly_snapshot_isolation_phoenix_fallback_proxy_and_client_zero_network(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O-05-T10: mode=ro no sidecars, WAL snapshot isolation, Phoenix fallback + 01c proxy/headers, client zero socket."""
    # 1. Verify open_readonly_sqlite_engine NEVER writes WAL/SHM sidecars or mutates a rollback-journal DB!
    archive_dir = tmp_path / "archive_ro"
    archive_dir.mkdir()
    archive_db = archive_dir / "archived.sqlite"
    raw_con = sqlite3.connect(archive_db)
    raw_con.execute("CREATE TABLE journal_events (event_id TEXT PRIMARY KEY, schema_version INT, env TEXT, scope_kind TEXT, scope_id TEXT, seq INT, ts TEXT, kind TEXT, is_fixture INT, payload TEXT)")
    raw_con.commit()
    raw_con.close()
    mtime_before = archive_db.stat().st_mtime_ns
    ro_engine = open_readonly_sqlite_engine(archive_db)
    try:
        assert is_readonly_sqlite_url(ro_engine.url) is True
        with pytest.raises(ValueError, match="mode=ro"):
            ensure_schema(ro_engine)
        ov_ro = compute_operator_overview(ro_engine, env="client")
        assert ov_ro.sessions_summary["completed_tasks_count"] == 0
        # Attempting a write MUST fail at SQLite layer!
        with pytest.raises(OperationalError), ro_engine.begin() as c:
            c.execute(text("CREATE TABLE should_fail (x INT)"))
    finally:
        ro_engine.dispose()
    assert [p.name for p in archive_dir.iterdir()] == ["archived.sqlite"]
    assert archive_db.stat().st_mtime_ns == mtime_before

    # 2. Consistent WAL snapshot isolation: 2nd connection commits a task AFTER 1st conn begins snapshot!
    db_path = tmp_path / "live_wal.sqlite"
    engine_1 = create_sqlite_engine(f"sqlite:///{db_path}")
    engine_2 = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        create_schema(engine_1)
        exporter = InMemorySpanExporter()
        telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
        store_1 = JournalStore(engine_1, env="eval", telemetry=telemetry)
        store_2 = JournalStore(engine_2, env="eval")

        store_1.open_session("s-snap-1", mode="work")
        r1 = store_1.start_request(scope_kind="session", scope_id="s-snap-1", request_kind="work_prompt", request_id="req-snap-1")
        # Include sensitive-looking user message and host IP inside SQLite to verify zero leakage in Operator API!
        store_1.record_message("s-snap-1", speaker="user", text="SECRET_CHAT_TEXT 192.0.2.55 root@host", parent_context=r1.telemetry_parent)
        store_1.record_model_started(
            "s-snap-1",
            role="local",
            turn_id="t-1",
            model_call_id="mc-snap-1",
            attempt_no=1,
            model_input={"prompt": "SECRET_PROMPT_TEXT"},
            sent_http_json={"messages": [{"content": "SECRET_WIRE_TEXT"}]},
            parent_context=r1.telemetry_parent,
        )
        store_1.record_model_finished(
            "s-snap-1",
            role="local",
            turn_id="t-1",
            model_call_id="mc-snap-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_000_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            thinking="SECRET_THINKING_TEXT",
            output={"content": "SECRET_MODEL_OUTPUT"},
            extra_metrics={"active_gpu_time_ns": 12_000_000_000, "gpu_complete": True, "ttft_ns": 150_000_000},
            parent_context=r1.telemetry_parent,
        )
        store_1.finish_request(r1.request_id, outcome="answered")

        # Open read snapshot on engine_1 and execute initial read to pin WAL read-mark!
        with engine_1.connect() as snap_conn, snap_conn.begin():
            ov_before = compute_operator_overview(snap_conn, env="eval")
            assert [r.request_id for r in ov_before.requests] == ["req-snap-1"]

            # Commit a brand-new task via independent 2nd connection WHILE snapshot is open!
            store_2.open_session("s-snap-2", mode="work")
            r2 = store_2.start_request(scope_kind="session", scope_id="s-snap-2", request_kind="work_prompt", request_id="req-snap-2")
            store_2.finish_request(r2.request_id, outcome="answered")

            # Same snapshot connection MUST still see ONLY req-snap-1 (zero torn reads!)
            _, _, count_inside, items_inside = list_operator_requests(snap_conn, env="eval")
            assert count_inside == 1
            assert [it.request_id for it in items_inside] == ["req-snap-1"]

        # New snapshot (refresh!) now sees BOTH req-snap-1 and req-snap-2!
        ov_after = compute_operator_overview(engine_1, env="eval")
        assert sorted(r.request_id for r in ov_after.requests) == ["req-snap-1", "req-snap-2"]

        # 3. Phoenix 01c proxy/header isolation + unreachable graceful fallback!
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("PHOENIX_CLIENT_HEADERS", "x-ambient-leak=LEAKED_ENV_HEADER")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-otel-leak=LEAKED_OTEL")

        seen_headers: list[dict[str, str]] = []
        phoenix_down = False

        def _mock_phoenix_handler(request: httpx.Request) -> httpx.Response:
            seen_headers.append({k.lower(): v for k, v in request.headers.items()})
            if phoenix_down:
                raise httpx.ConnectError("Phoenix stopped")
            if request.url.path == "/healthz":
                return httpx.Response(200, json={"ok": True})
            if request.url.path == "/arize_phoenix_version":
                return httpx.Response(200, text="13.10.0")
            if request.url.path == "/v1/projects":
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {"id": "UHJvamVjdDox", "name": "default"},
                        ],
                        "next_cursor": None,
                    },
                )
            if request.url.path.endswith("/spans"):
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "U3BhbjoxMjg5MA==",
                                "context": {
                                    "trace_id": r1.trace_id,
                                    "span_id": r1.root_span_id,
                                },
                                "parent_id": None,
                            }
                        ],
                        "next_cursor": None,
                    },
                )
            return httpx.Response(404)

        static_dir = tmp_path / "dist_mock"
        static_dir.mkdir()
        (static_dir / "index.html").write_text("<html><body>STACKHAND_SPA</body></html>", encoding="utf-8")

        eval_cfg = build_stand_config(
            db_url=f"sqlite:///{db_path}",
            tracing_enabled=True,
            phoenix_otlp_endpoint="http://phoenix.local:6006/v1/traces",
            phoenix_api_key="EXPLICIT_TEST_TOKEN",
            static_dir=static_dir,
        )
        eval_app = create_app(
            engine=engine_1,
            journal=store_1,
            config=eval_cfg,
            telemetry=telemetry,
            phoenix_base_url="http://phoenix.local:6006",
            phoenix_transport=httpx.MockTransport(_mock_phoenix_handler),
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=eval_app),
            base_url="http://testserver",
        ) as client:
            # SPA route `/operator` serves index.html with no-store!
            spa_res = await client.get("/operator")
            assert spa_res.status_code == 200
            assert "STACKHAND_SPA" in spa_res.text
            assert spa_res.headers["cache-control"] == "no-store"

            # Overview & trace detail when Phoenix is available
            ov_resp = await client.get("/api/operator/overview")
            assert ov_resp.status_code == 200
            assert ov_resp.headers["cache-control"] == "no-store"
            assert ov_resp.json()["phoenix_status"] == "available"

            tr_resp = await client.get(f"/api/operator/traces/{r1.trace_id}")
            assert tr_resp.status_code == 200
            assert tr_resp.headers["cache-control"] == "no-store"
            tr_json = tr_resp.json()
            assert tr_json["phoenix_status"] == "verified"
            expected_trace_url = f"http://phoenix.local:6006/projects/UHJvamVjdDox/traces/{r1.trace_id}"
            assert tr_json["phoenix_url"] == expected_trace_url
            assert "/projects/default/" not in tr_resp.text
            assert "selectedSpanId=" not in tr_resp.text
            root_steps = [s for s in tr_json["steps"] if s["span_id"] == r1.root_span_id]
            assert root_steps
            assert all(
                s["phoenix_span_url"] == f"{expected_trace_url}?selectedSpanNodeId=U3BhbjoxMjg5MA%3D%3D"
                for s in root_steps
            )

            # Verify ZERO secret / PII / prompt / thinking / chat text / IP leakage on minimized /overview & /requests!
            reqs_resp = await client.get("/api/operator/requests")
            assert reqs_resp.status_code == 200
            assert reqs_resp.headers["cache-control"] == "no-store"
            for resp_text in (ov_resp.text, reqs_resp.text):
                for forbidden in (
                    "SECRET_CHAT_TEXT",
                    "SECRET_PROMPT_TEXT",
                    "SECRET_WIRE_TEXT",
                    "SECRET_THINKING_TEXT",
                    "SECRET_MODEL_OUTPUT",
                    "192.0.2.55",
                    "EXPLICIT_TEST_TOKEN",
                ):
                    assert forbidden not in resp_text

            # U-P15 Direct User Override: /api/operator/traces/{trace_id} preserves unredacted tester diagnostics
            # and stand IPs while NEVER leaking Phoenix API tokens or SSH PEM private keys!
            assert "EXPLICIT_TEST_TOKEN" not in tr_resp.text
            assert "SECRET_CHAT_TEXT 192.0.2.55 root@host" in tr_resp.text
            assert "SECRET_WIRE_TEXT" in tr_resp.text
            assert "SECRET_THINKING_TEXT" in tr_resp.text
            assert "SECRET_MODEL_OUTPUT" in tr_resp.text
            assert tr_json["task_digest"]["user_prompts"] == ["SECRET_CHAT_TEXT 192.0.2.55 root@host"]
            assert tr_json["task_digest"]["agents_invoked"] == ["local"]
            assert tr_json["task_digest"]["model_calls_count"] == 1
            assert tr_json["task_digest"]["total_gpu_seconds"] == pytest.approx(12.0)
            assert tr_json["task_digest"]["total_gpu_cost_usd"] == pytest.approx(12.0 * 0.50 / 3600.0)

            # Verify 01c header discipline: explicit Bearer present, zero ambient env headers leaked!
            assert seen_headers
            for hdrs in seen_headers:
                assert hdrs.get("authorization") == "Bearer EXPLICIT_TEST_TOKEN"
                assert "x-ambient-leak" not in hdrs
                assert "x-otel-leak" not in hdrs

            # Disable Phoenix -> overview & trace MUST still return 200 with full local SQLite numbers + explicit gap!
            phoenix_down = True
            ov_down = await client.get("/api/operator/overview")
            assert ov_down.status_code == 200
            ov_down_json = ov_down.json()
            assert ov_down_json["phoenix_status"] == "unreachable"
            assert ov_down_json["sessions_summary"]["completed_tasks_count"] == 2
            assert any(g["code"] == "phoenix_unreachable" for g in ov_down_json["gaps"])

            tr_down = await client.get(f"/api/operator/traces/{r1.trace_id}")
            assert tr_down.status_code == 200
            tr_down_json = tr_down.json()
            assert tr_down_json["phoenix_status"] == "unreachable"
            assert tr_down_json["phoenix_url"] is None
            assert len(tr_down_json["steps"]) > 0
            assert any(g["code"] == "phoenix_unreachable" for g in tr_down_json["gaps"])

        await eval_app.state.services.session_manager.shutdown()
        telemetry.shutdown()
    finally:
        engine_1.dispose()
        engine_2.dispose()

    # 4. Client mode: STRICTLY ZERO outbound sockets (enforced via pytest-socket!)
    client_db = tmp_path / "client_only.sqlite"
    c_engine = create_sqlite_engine(f"sqlite:///{client_db}")
    try:
        create_schema(c_engine)
        c_store = JournalStore(c_engine, env="client")
        c_store.open_session("s-cli", mode="work")
        c_req = c_store.start_request(scope_kind="session", scope_id="s-cli", request_kind="work_prompt", request_id="req-cli")
        c_store.finish_request(c_req.request_id, outcome="answered")
        c_app = create_app(engine=c_engine, journal=c_store, config=build_client_config(db_url=f"sqlite:///{client_db}"))

        pytest_socket.disable_socket()
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=c_app),
                base_url="http://testserver",
            ) as c_client:
                c_ov = await c_client.get("/api/operator/overview")
                assert c_ov.status_code == 200
                assert c_ov.json()["phoenix_status"] == "disabled_client"

                c_reqs = await c_client.get("/api/operator/requests")
                assert c_reqs.status_code == 200
                assert c_reqs.json()["total_count"] == 1

                c_tr = await c_client.get(f"/api/operator/traces/{c_req.trace_id}")
                assert c_tr.status_code == 200
                assert c_tr.json()["phoenix_status"] == "disabled_client"
                assert c_tr.json()["phoenix_url"] is None
        finally:
            pytest_socket.enable_socket()
        await c_app.state.services.session_manager.shutdown()
    finally:
        c_engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T11: Delete 2nd model.finished + add model.preflight(sent=False)
# ---------------------------------------------------------------------------


def test_o05_t11_unterminated_attempt_coverage_and_preflight_rejection(tmp_path: Path) -> None:
    """O-05-T11: 2 sends (1 unterminated) -> TTFT 1/2, GPU 1/2, cost None (lower bound kept), preflight separate."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t11.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-t11", mode="work")
        req = store.start_request(scope_kind="session", scope_id="s-t11", request_kind="work_prompt", request_id="req-t11")

        # Send 1: measured TTFT + GPU
        store.record_model_started("s-t11", role="local", turn_id="t-1", model_call_id="mc-1", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished(
            "s-t11",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=15_000_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={"ttft_ns": 120_000_000, "active_gpu_time_ns": 18_000_000_000, "gpu_complete": True},
            parent_context=req.telemetry_parent,
        )

        # Send 2: measured initially, then we delete its model.finished row!
        store.record_model_started("s-t11", role="local", turn_id="t-2", model_call_id="mc-2", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        fin2 = store.record_model_finished(
            "s-t11",
            role="local",
            turn_id="t-2",
            model_call_id="mc-2",
            attempt_no=1,
            status="ok",
            elapsed_ns=15_000_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            extra_metrics={"ttft_ns": 240_000_000, "active_gpu_time_ns": 18_000_000_000, "gpu_complete": True},
            parent_context=req.telemetry_parent,
        )

        # Pre-send context overflow rejection (`sent=False`)
        store.record_model_preflight(
            "s-t11",
            model_call_id="mc-overflow",
            sent=False,
            reason="context_overflow",
            input_tokens=62000,
            role="local",
            turn_id="t-3",
            parent_context=req.telemetry_parent,
        )
        store.finish_request(req.request_id, outcome="model_limit")

        # Delete 2nd model.finished + its validation row (simulating lost crash finish!)
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM model_dispatch_validations WHERE model_call_id = 'mc-2'"))
            conn.execute(text("DELETE FROM journal_events WHERE event_id = :eid"), {"eid": fin2.event_id})

        ov = compute_operator_overview(engine, env="eval", gpu_hourly_rate_usd=0.50)
        att = ov.attempts_and_ttft
        assert att["physical_sends"] == 2
        assert att["unterminated_attempts"] == 1
        assert att["preflight_rejections"] == 1
        assert att["preflight_rejection_reasons"] == {"context_overflow": 1}
        assert att["ttft"]["coverage_label"] == "1/2"
        assert att["ttft"]["p50_ms"] == pytest.approx(120.0)

        gc = ov.gpu_and_cost
        assert gc["attempt_coverage_label"] == "1/2"
        assert gc["total_cost_usd"] is None
        assert gc["measured_gpu_seconds_lower_bound"] == pytest.approx(18.0)

        task_row = ov.requests[0]
        assert task_row.gpu_complete is False
        assert task_row.gpu_cost_usd is None
        assert task_row.gpu_measured_lower_bound_s == pytest.approx(18.0)
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# O-05-T12: SQLite vs O-04 strict v2 bundle parity + delete mdv OR conflict fmt_schema
#           (even while tool.finished remains!) -> ZERO COALESCE / tool.finished masking
# ---------------------------------------------------------------------------


def test_o05_t12_sqlite_vs_o04_bundle_parity_and_missing_or_conflicting_mdv(tmp_path: Path) -> None:
    """O-05-T12: Exact SQLite vs O-04 v2 bundle parity; missing or conflicting mdv -> None + gap (zero masking)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'o05_t12.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-t12", mode="work")
        req = store.start_request(scope_kind="session", scope_id="s-t12", request_kind="work_prompt", request_id="req-t12")

        # Call 1: valid + executed tool.finished
        store.record_model_started("s-t12", role="local", turn_id="t-1", model_call_id="mc-ok", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished(
            "s-t12",
            role="local",
            turn_id="t-1",
            model_call_id="mc-ok",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_000_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            parent_context=req.telemetry_parent,
        )
        store.record_tool_finished(
            "s-t12",
            call_id="c-ok",
            name="host.now_resources",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T10:00:00Z", "warnings": [], "truncated": False},
            role="local",
            turn_id="t-1",
            model_call_id="mc-ok",
            parent_context=req.telemetry_parent,
        )

        # Call 2: schema error
        store.record_model_started("s-t12", role="local", turn_id="t-2", model_call_id="mc-bad", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        store.record_model_finished(
            "s-t12",
            role="local",
            turn_id="t-2",
            model_call_id="mc-bad",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_000_000_000,
            expected_tool=True,
            format_valid=None,
            parent_context=req.telemetry_parent,
        )
        store.record_tool_rejected(
            "s-t12",
            call_id="c-bad",
            name="host.now_resources",
            args={"bad": 1},
            reason="invalid_args",
            format_valid=False,
            fmt_json=True,
            fmt_schema=False,
            role="local",
            turn_id="t-2",
            model_call_id="mc-bad",
            parent_context=req.telemetry_parent,
        )
        store.finish_request(req.request_id, outcome="answered")

        # Export into Senior O's O-04 strict v2 bundle directory layout (`events.json` + `model_dispatch_validations.json` + `manifest.json`)
        o04_dir = tmp_path / "o04_v2_bundle"
        o04_dir.mkdir()
        with engine.connect() as conn:
            evs_rows = [
                {**dict(r), "payload": json.loads(str(r["payload"]))}
                for r in conn.execute(
                    text("SELECT * FROM journal_events ORDER BY scope_kind, scope_id, seq, event_id")
                ).mappings().all()
            ]
            mdv_rows = [
                dict(r)
                for r in conn.execute(
                    text("SELECT * FROM model_dispatch_validations ORDER BY scope_kind, scope_id, model_call_id")
                ).mappings().all()
            ]

        (o04_dir / "manifest.json").write_text(
            json.dumps({"schema_version": 2, "env": "eval", "bundle_id": "o04-t12"}),
            encoding="utf-8",
        )
        (o04_dir / "events.json").write_text(json.dumps(evs_rows), encoding="utf-8")
        (o04_dir / "model_dispatch_validations.json").write_text(json.dumps(mdv_rows), encoding="utf-8")

        # 1. Baseline parity: SQLite == O-04 strict v2 bundle (even WITHOUT request_records.json!)
        ov_sql = compute_operator_overview(engine, env="eval")
        ov_o04 = compute_operator_overview_from_bundle(o04_dir, env="eval")
        assert ov_sql.format_breakdown == ov_o04.format_breakdown
        assert ov_sql.slis == ov_o04.slis
        assert ov_sql.format_breakdown["format_valid_pct"] == pytest.approx(50.0)
        assert ov_sql.format_breakdown["fmt_json_fail_pct"] == pytest.approx(0.0)
        assert ov_sql.format_breakdown["fmt_schema_fail_pct"] == pytest.approx(50.0)
        assert ov_sql.format_breakdown["incomplete"] is False

        # 2. Delete model_dispatch_validations row for succeeded call `mc-ok` (KEEPING tool.finished & payload.format_valid!)
        missing_dir = tmp_path / "o04_missing_mdv"
        missing_dir.mkdir()
        (missing_dir / "manifest.json").write_text((o04_dir / "manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
        (missing_dir / "events.json").write_text((o04_dir / "events.json").read_text(encoding="utf-8"), encoding="utf-8")
        (missing_dir / "model_dispatch_validations.json").write_text(
            json.dumps([m for m in mdv_rows if m["model_call_id"] != "mc-ok"]),
            encoding="utf-8",
        )
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM model_dispatch_validations WHERE model_call_id = 'mc-ok'"))

        ov_sql_miss = compute_operator_overview(engine, env="eval")
        ov_o04_miss = compute_operator_overview_from_bundle(missing_dir, env="eval")
        for rep in (ov_sql_miss, ov_o04_miss):
            assert rep.slis["format_valid_pct"] is None
            assert rep.format_breakdown["fmt_json_fail_pct"] is None
            assert rep.format_breakdown["fmt_schema_fail_pct"] is None
            assert rep.format_breakdown["incomplete"] is True
            assert "missing_dispatch_validation" in rep.slis["format_valid_incomplete_reasons"]
            assert any(g.code == "missing_dispatch_validation" and g.model_call_id == "mc-ok" for g in rep.gaps)
        assert ov_sql_miss.format_breakdown == ov_o04_miss.format_breakdown

        # 3. Restore mdv row & mutate ONLY fmt_schema on `mc-ok` (0 instead of 1) -> conflict detected in BOTH!
        conflicted_mdvs = [
            ({**m, "fmt_schema": 0} if m["model_call_id"] == "mc-ok" else m)
            for m in mdv_rows
        ]
        conflict_dir = tmp_path / "o04_conflict_mdv"
        conflict_dir.mkdir()
        (conflict_dir / "manifest.json").write_text((o04_dir / "manifest.json").read_text(encoding="utf-8"), encoding="utf-8")
        (conflict_dir / "events.json").write_text((o04_dir / "events.json").read_text(encoding="utf-8"), encoding="utf-8")
        (conflict_dir / "model_dispatch_validations.json").write_text(json.dumps(conflicted_mdvs), encoding="utf-8")

        ok_mdv = next(m for m in mdv_rows if m["model_call_id"] == "mc-ok")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO model_dispatch_validations "
                    "(scope_kind, scope_id, model_call_id, format_valid, fmt_json, fmt_schema, executed, first_problem, linked_event_id, ts) "
                    "VALUES (:sk, :sid, :mcid, :fv, :fj, 0, :ex, :fp, :leid, :ts)"
                ),
                {
                    "sk": ok_mdv["scope_kind"],
                    "sid": ok_mdv["scope_id"],
                    "mcid": ok_mdv["model_call_id"],
                    "fv": ok_mdv["format_valid"],
                    "fj": ok_mdv["fmt_json"],
                    "ex": ok_mdv["executed"],
                    "fp": ok_mdv["first_problem"],
                    "leid": ok_mdv["linked_event_id"],
                    "ts": ok_mdv["ts"],
                },
            )

        ov_sql_conf = compute_operator_overview(engine, env="eval")
        ov_o04_conf = compute_operator_overview_from_bundle(conflict_dir, env="eval")
        for rep in (ov_sql_conf, ov_o04_conf):
            assert rep.slis["format_valid_pct"] is None
            assert rep.format_breakdown["fmt_schema_fail_pct"] is None
            assert rep.format_breakdown["incomplete"] is True
            assert rep.has_conflicts is True
            assert any(g.code == "conflicting_dispatch_validation" and g.model_call_id == "mc-ok" for g in rep.gaps)
        assert ov_sql_conf.format_breakdown == ov_o04_conf.format_breakdown
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# CP-O1 Contract Fix Regression: `stackhand.turn_id` on TOOL spans + terminal `stackhand.event_id`
# ---------------------------------------------------------------------------


def test_cp_o1_tool_span_turn_id_and_terminal_event_id_attributes(tmp_path: Path) -> None:
    """CP-O1 (O-03 #1 / O-03-T13): TOOL spans carry stackhand.turn_id; finished spans carry terminal stackhand.event_id."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'cp_o1.sqlite'}")
    exporter = InMemorySpanExporter()
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", telemetry=telemetry)
        store.open_session("s-cpo1", mode="work")
        req = store.start_request(scope_kind="session", scope_id="s-cpo1", request_kind="work_prompt", request_id="req-cpo1")

        store.record_agent_started("s-cpo1", run_id="run-1", parent_call_id="del-1", server_id="srv-1", task="disk", parent_context=req.telemetry_parent)
        store.record_turn_started("session", "s-cpo1", role="local", turn_id="turn-42", run_id="run-1", parent_context=req.telemetry_parent)
        store.record_model_started("s-cpo1", role="local", turn_id="turn-42", run_id="run-1", model_call_id="mc-42", attempt_no=1, model_input={}, sent_http_json={}, parent_context=req.telemetry_parent)
        mf_pos = store.record_model_finished(
            "s-cpo1",
            role="local",
            turn_id="turn-42",
            run_id="run-1",
            model_call_id="mc-42",
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            parent_context=req.telemetry_parent,
        )
        store.record_tool_started(
            "s-cpo1",
            call_id="call-42",
            name="host.volumes_usage",
            args={},
            role="local",
            turn_id="turn-42",
            run_id="run-1",
            model_call_id="mc-42",
            server_id="srv-1",
            tool_class="handle_a",
            parent_context=req.telemetry_parent,
        )
        tf_pos = store.record_tool_finished(
            "s-cpo1",
            call_id="call-42",
            name="host.volumes_usage",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T10:00:00Z", "warnings": [], "truncated": False},
            role="local",
            turn_id="turn-42",
            run_id="run-1",
            model_call_id="mc-42",
            server_id="srv-1",
            tool_class="handle_a",
            parent_context=req.telemetry_parent,
        )
        turn_fin_pos = store.record_turn_finished("session", "s-cpo1", role="local", turn_id="turn-42", run_id="run-1", outcome="ok", parent_context=req.telemetry_parent)
        agent_fin_pos = store.record_agent_finished("s-cpo1", run_id="run-1", parent_call_id="del-1", outcome="answer", result={"action": "answer", "text": "ok"}, parent_context=req.telemetry_parent)
        store.finish_request(req.request_id, outcome="answered", event_id="evt-req-fin-cpo1")

        spans = exporter.get_finished_spans()
        by_name = {s.name: dict(s.attributes or {}) for s in spans}

        tool_attrs = by_name["stackhand.tool.host.volumes_usage"]
        assert tool_attrs["stackhand.turn_id"] == "turn-42"
        assert tool_attrs["stackhand.model_call_id"] == "mc-42"
        assert tool_attrs["stackhand.server_id"] == "srv-1"
        assert tool_attrs["stackhand.event_id"] == tf_pos.event_id

        assert by_name["stackhand.model.local"]["stackhand.event_id"] == mf_pos.event_id
        assert by_name["stackhand.turn.local"]["stackhand.event_id"] == turn_fin_pos.event_id
        assert by_name["stackhand.agent.local"]["stackhand.event_id"] == agent_fin_pos.event_id
        assert by_name["stackhand.request.work_prompt"]["stackhand.event_id"] == "evt-req-fin-cpo1"
    finally:
        telemetry.shutdown()
        engine.dispose()


# ---------------------------------------------------------------------------
# U-P14b: Phoenix 22.3.0 Relay Global ID Deep-Links & Strict Fallbacks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p14b_phoenix_relay_global_id_deeplinks_and_fallbacks(tmp_path: Path) -> None:
    """U-P14b: Relay project/span node IDs, missing span_node_id fallback, unresolved project->None, client zero-import."""
    import sys

    db_path = tmp_path / "u_p14b_eval.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval", telemetry=telemetry)
        store.open_session("s-p14b", mode="work")
        req = store.start_request(
            scope_kind="session",
            scope_id="s-p14b",
            request_kind="work_prompt",
            request_id="req-p14b",
        )
        span_with_node_id = "1111222233334444"
        span_without_node_id = "5555666677778888"

        # Seed three distinct journal steps on the same trace via real JournalStore APIs:
        # 1) span_id present WITH Relay span_node_id in Phoenix response -> ?selectedSpanNodeId=...
        # 2) span_id present WITHOUT Relay span_node_id in Phoenix response -> trace URL (NO ?selectedSpanId=)
        # 3) span_id is None -> phoenix_span_url is None
        store.record_turn_started(
            "session",
            "s-p14b",
            role="orchestrator",
            turn_id="t-1",
            event_id="evt-p14b-with-node",
            parent_context=req.telemetry_parent,
        )
        store.record_turn_finished(
            "session",
            "s-p14b",
            role="orchestrator",
            turn_id="t-1",
            outcome="continue",
            event_id="evt-p14b-missing-node",
            parent_context=req.telemetry_parent,
        )
        store.record_state_read(
            "session",
            "s-p14b",
            scope="session",
            role="orchestrator",
            turn_id="t-1",
            field_name="servers",
            source="sqlite",
            event_id="evt-p14b-no-span",
            parent_context=req.telemetry_parent,
        )
        store.finish_request(req.request_id, outcome="answered")

        with engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE journal_events SET span_id = :sid, trace_id = :tid, request_id = :rid "
                    "WHERE event_id = :eid"
                ),
                {
                    "sid": span_with_node_id,
                    "tid": req.trace_id,
                    "rid": req.request_id,
                    "eid": "evt-p14b-with-node",
                },
            )
            conn.execute(
                text(
                    "UPDATE journal_events SET span_id = :sid, trace_id = :tid, request_id = :rid "
                    "WHERE event_id = :eid"
                ),
                {
                    "sid": span_without_node_id,
                    "tid": req.trace_id,
                    "rid": req.request_id,
                    "eid": "evt-p14b-missing-node",
                },
            )
            conn.execute(
                text(
                    "UPDATE journal_events SET span_id = NULL, trace_id = :tid, request_id = :rid "
                    "WHERE event_id = :eid"
                ),
                {
                    "tid": req.trace_id,
                    "rid": req.request_id,
                    "eid": "evt-p14b-no-span",
                },
            )

        projects_mode = "ok"  # "ok" | "404" | "missing_default"

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/arize_phoenix_version":
                return httpx.Response(200, text="22.3.0")
            if request.url.path == "/v1/projects":
                if projects_mode == "404":
                    return httpx.Response(404, json={"detail": "not found"})
                if projects_mode == "missing_default":
                    return httpx.Response(
                        200,
                        json={"data": [{"id": "UHJvamVjdDoy", "name": "other"}], "next_cursor": None},
                    )
                return httpx.Response(
                    200,
                    json={"data": [{"id": "UHJvamVjdDox", "name": "default"}], "next_cursor": None},
                )
            if request.url.path.endswith("/spans"):
                return httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "id": "U3BhbjoxMDA=",
                                "context": {"trace_id": req.trace_id, "span_id": req.root_span_id},
                                "parent_id": None,
                            },
                            {
                                "id": "U3BhbjoxMjg5MA==",
                                "context": {"trace_id": req.trace_id, "span_id": span_with_node_id},
                                "parent_id": req.root_span_id,
                            },
                            {
                                # Deliberately NO "id" field -> span_node_id absent!
                                "context": {"trace_id": req.trace_id, "span_id": span_without_node_id},
                                "parent_id": req.root_span_id,
                            },
                        ],
                        "next_cursor": None,
                    },
                )
            return httpx.Response(404)

        eval_cfg = build_stand_config(
            db_url=f"sqlite:///{db_path}",
            tracing_enabled=True,
            phoenix_otlp_endpoint="http://phoenix.local:6006/v1/traces",
        )
        app = create_app(
            engine=engine,
            journal=store,
            config=eval_cfg,
            telemetry=telemetry,
            phoenix_base_url="http://phoenix.local:6006",
            phoenix_transport=httpx.MockTransport(_handler),
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1 & 2. Resolved project_node_id + mixed span_node_id presence
            resp_ok = await client.get(f"/api/operator/traces/{req.trace_id}")
            assert resp_ok.status_code == 200
            data_ok = resp_ok.json()
            expected_base = f"http://phoenix.local:6006/projects/UHJvamVjdDox/traces/{req.trace_id}"
            assert data_ok["phoenix_status"] == "verified"
            assert data_ok["phoenix_url"] == expected_base
            assert "/projects/default/" not in resp_ok.text
            assert "selectedSpanId=" not in resp_ok.text

            steps_by_id = {s["event_id"]: s for s in data_ok["steps"]}
            assert (
                steps_by_id["evt-p14b-with-node"]["phoenix_span_url"]
                == f"{expected_base}?selectedSpanNodeId=U3BhbjoxMjg5MA%3D%3D"
            )
            assert steps_by_id["evt-p14b-with-node"]["phoenix_span_verified"] is True
            assert steps_by_id["evt-p14b-missing-node"]["phoenix_span_url"] == expected_base
            assert steps_by_id["evt-p14b-missing-node"]["phoenix_span_verified"] is True
            assert steps_by_id["evt-p14b-no-span"]["phoenix_span_url"] is None

            # 3a. Unresolved project_node_id (/v1/projects 404) -> trace & ALL step URLs MUST be None!
            projects_mode = "404"
            resp_404 = await client.get(f"/api/operator/traces/{req.trace_id}")
            assert resp_404.status_code == 200
            data_404 = resp_404.json()
            assert data_404["phoenix_url"] is None
            assert all(s["phoenix_span_url"] is None for s in data_404["steps"])
            assert "/projects/default/" not in resp_404.text
            assert "selectedSpanId=" not in resp_404.text

            # 3b. Unresolved project_node_id (project "default" absent) -> trace & ALL step URLs MUST be None!
            projects_mode = "missing_default"
            resp_missing = await client.get(f"/api/operator/traces/{req.trace_id}")
            assert resp_missing.status_code == 200
            data_missing = resp_missing.json()
            assert data_missing["phoenix_url"] is None
            assert all(s["phoenix_span_url"] is None for s in data_missing["steps"])
            assert "/projects/default/" not in resp_missing.text

        await app.state.services.session_manager.shutdown()
        telemetry.shutdown()
    finally:
        engine.dispose()

    # 4. Client mode: ZERO network sockets AND ZERO lazy import of `stackhand.observability.phoenix`!
    saved_phoenix_mod = sys.modules.pop("stackhand.observability.phoenix", None)
    client_db = tmp_path / "u_p14b_client.sqlite"
    c_engine = create_sqlite_engine(f"sqlite:///{client_db}")
    try:
        create_schema(c_engine)
        c_store = JournalStore(c_engine, env="client")
        c_store.open_session("s-p14b-cli", mode="work")
        c_req = c_store.start_request(
            scope_kind="session",
            scope_id="s-p14b-cli",
            request_kind="work_prompt",
            request_id="req-p14b-cli",
        )
        c_store.finish_request(c_req.request_id, outcome="answered")
        c_app = create_app(
            engine=c_engine,
            journal=c_store,
            config=build_client_config(db_url=f"sqlite:///{client_db}"),
        )

        pytest_socket.disable_socket()
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=c_app),
                base_url="http://testserver",
            ) as c_client:
                c_tr = await c_client.get(f"/api/operator/traces/{c_req.trace_id}")
                assert c_tr.status_code == 200
                c_data = c_tr.json()
                assert c_data["phoenix_status"] == "disabled_client"
                assert c_data["phoenix_url"] is None
                assert all(s["phoenix_span_url"] is None for s in c_data["steps"])
        finally:
            pytest_socket.enable_socket()

        assert "stackhand.observability.phoenix" not in sys.modules
        await c_app.state.services.session_manager.shutdown()
    finally:
        if saved_phoenix_mod is not None:
            sys.modules["stackhand.observability.phoenix"] = saved_phoenix_mod
        c_engine.dispose()


# ---------------------------------------------------------------------------
# U-P15: Full Tester-Grade Trace Inspector Payloads, Task Digest & PEM-Only Scrubbing
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_u_p15_rich_trace_inspector_payloads_task_digest_and_pem_only_scrubbing(
    tmp_path: Path,
) -> None:
    """U-P15: Unredacted trace steps + mdv first_problem join + task_digest + targeted PEM-only scrubbing."""
    db_path = tmp_path / "u_p15_trace_inspector.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")

        # --- Trace 1: Rich multi-agent `add` scenario with cards, question, mdv first_problem, GPU cost ---
        store.open_session("s-p15-rich", mode="add")
        req1 = store.start_request(
            scope_kind="session",
            scope_id="s-p15-rich",
            request_kind="add_session",
            request_id="req-p15-rich",
        )
        store.record_message(
            "s-p15-rich",
            speaker="user",
            text="Добавь сервер 10.20.30.40 (db-prod-01.internal)",
            parent_context=req1.telemetry_parent,
        )
        # Duplicate user prompt -> deduplicated in task_digest.user_prompts!
        store.record_message(
            "s-p15-rich",
            speaker="user",
            text="Добавь сервер 10.20.30.40 (db-prod-01.internal)",
            parent_context=req1.telemetry_parent,
        )

        # Turn 1 (inspector): LangChain `type` messages -> normalized `role` + thinking + output + tool call
        store.record_turn_started(
            "session",
            "s-p15-rich",
            role="inspector",
            turn_id="t-1",
            parent_context=req1.telemetry_parent,
        )
        ms1_pos = store.record_model_started(
            "s-p15-rich",
            role="inspector",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            model_input={
                "messages": [
                    {"type": "system", "content": "SYS_PROMPT_INSPECTOR"},
                    {"type": "human", "content": "Inspect host 10.20.30.40"},
                ]
            },
            sent_http_json={},
            parent_context=req1.telemetry_parent,
        )
        mf1_pos = store.record_model_finished(
            "s-p15-rich",
            role="inspector",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=900_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            thinking="Проверяю железо на 10.20.30.40 через insp.hardware",
            output={
                "content": "",
                "done_reason": "stop",
                "ollama_tool_calls": [
                    {"id": "c1", "function": {"name": "insp.hardware", "arguments": {"target": "10.20.30.40"}}}
                ],
                "tool_calls": [{"id": "c1", "name": "insp.hardware", "args": {"target": "10.20.30.40"}}],
                "invalid_tool_calls": [],
            },
            extra_metrics={"active_gpu_time_ns": 12_000_000_000, "gpu_complete": True, "ttft_ns": 120_000_000},
            parent_context=req1.telemetry_parent,
        )
        ts1_pos = store.record_tool_started(
            "s-p15-rich",
            call_id="c1",
            name="insp.hardware",
            args={"target": "10.20.30.40"},
            role="inspector",
            turn_id="t-1",
            model_call_id="mc-1",
            tool_class="handle_insp",
            parent_context=req1.telemetry_parent,
        )
        tf1_pos = store.record_tool_finished(
            "s-p15-rich",
            call_id="c1",
            name="insp.hardware",
            args={"target": "10.20.30.40"},
            outcome="ok",
            result={
                "data": [{"cpu": 8, "ip": "10.20.30.40"}],
                "observed_at": "2026-10-20T12:00:00Z",
                "warnings": [],
                "truncated": False,
            },
            wire_str='{"data":[{"cpu":8,"ip":"10.20.30.40"}],"observed_at":"2026-10-20T12:00:00Z","truncated":false,"warnings":[]}',
            role="inspector",
            turn_id="t-1",
            model_call_id="mc-1",
            tool_class="handle_insp",
            parent_context=req1.telemetry_parent,
        )
        tfin1_pos = store.record_turn_finished(
            "session",
            "s-p15-rich",
            role="inspector",
            turn_id="t-1",
            outcome="handoff",
            next_node="curator",
            parent_context=req1.telemetry_parent,
        )

        # Turn 2 (curator): sent_http_json fallback + tool.rejected + mdv.first_problem join + turn retry
        store.record_turn_started(
            "session",
            "s-p15-rich",
            role="curator",
            turn_id="t-2",
            parent_context=req1.telemetry_parent,
        )
        ms2_pos = store.record_model_started(
            "s-p15-rich",
            role="curator",
            turn_id="t-2",
            model_call_id="mc-2",
            attempt_no=1,
            model_input={},
            sent_http_json={
                "messages": [
                    {"role": "system", "content": "SYS_CURATOR"},
                    {"role": "user", "content": "Собери карточку для 10.20.30.40"},
                ]
            },
            parent_context=req1.telemetry_parent,
        )
        mf2_pos = store.record_model_finished(
            "s-p15-rich",
            role="curator",
            turn_id="t-2",
            model_call_id="mc-2",
            attempt_no=1,
            status="ok",
            elapsed_ns=1_100_000_000,
            expected_tool=True,
            format_valid=None,
            thinking="Попробую вызвать несколько инструментов сразу",
            output={"content": "", "done_reason": "stop", "ollama_tool_calls": [{"id": "b1"}, {"id": "b2"}]},
            extra_metrics={"active_gpu_time_ns": 24_000_000_000, "gpu_complete": True},
            parent_context=req1.telemetry_parent,
        )
        fp_obj = {"kind": "call_count_multiple", "path": None, "message": "получено вызовов — 4"}
        rej_pos = store.record_tool_rejected(
            "s-p15-rich",
            call_id="c-rej",
            name="propose-card",
            args={"server_name": "Бухгалтерия Docker"},
            reason="call_count_multiple",
            format_valid=False,
            fmt_json=True,
            fmt_schema=False,
            first_problem=fp_obj,
            role="curator",
            turn_id="t-2",
            model_call_id="mc-2",
            parent_context=req1.telemetry_parent,
        )
        tfin2_pos = store.record_turn_finished(
            "session",
            "s-p15-rich",
            role="curator",
            turn_id="t-2",
            outcome="retry",
            first_problem=fp_obj,
            parent_context=req1.telemetry_parent,
        )

        # Tool error + SSH attempt error + add.step + question + card + final assistant reply
        terr_pos = store.record_tool_finished(
            "s-p15-rich",
            call_id="c-err",
            name="host.volumes_usage",
            args={"window": "15m"},
            outcome="error",
            error={
                "code": "infra",
                "subcode": "timeout",
                "comment": "SSH timeout connecting to 10.20.30.40",
                "example": "Повторите запрос позже",
            },
            role="curator",
            turn_id="t-2",
            tool_class="handle_a",
            parent_context=req1.telemetry_parent,
        )
        ssh_pos = store.record_ssh_attempt(
            "session",
            "s-p15-rich",
            attempt_no=0,
            outcome="timeout",
            error_code="timeout",
            parent_context=req1.telemetry_parent,
        )
        add_pos = store.record_add_step(
            scope_kind="session",
            scope_id="s-p15-rich",
            step="curator_card",
            outcome="shown",
            details={"server_name": "Бухгалтерия Docker", "host_ip": "10.20.30.40"},
            parent_context=req1.telemetry_parent,
        )
        q_pos = store.record_question(
            "s-p15-rich",
            wait_id="w-q1",
            text="Подтвердить тег docker для 10.20.30.40?",
            options=["Да", "Нет"],
            role="curator",
            parent_context=req1.telemetry_parent,
        )
        card_pos = store.record_card(
            "s-p15-rich",
            wait_id="w-c1",
            revision=1,
            card={
                "server_name": "Бухгалтерия Docker",
                "short_desc": "Сервер 1С и Docker на 10.20.30.40",
                "tags": ["docker", "host"],
                "tags_short_desc": {
                    "docker": "Контейнеры 1С и PostgreSQL",
                    "host": "Ubuntu 24.04 LTS, 8 vCPU",
                },
            },
            consent_text="Установить минимальный тулкит наблюдения?",
            role="curator",
            parent_context=req1.telemetry_parent,
        )
        _, reply_pos = store.record_message(
            "s-p15-rich",
            speaker="assistant",
            text="Сервер Бухгалтерия Docker (10.20.30.40) успешно добавлен.",
            parent_context=req1.telemetry_parent,
        )
        store.close_session("s-p15-rich", reason="added", parent_context=req1.telemetry_parent)
        store.finish_request(req1.request_id, outcome="added", close_reason="added")

        # --- Trace 2: Defense-in-depth PEM private key scrubbing across ALL rich fields + incomplete GPU ---
        store.open_session("s-p15-pem", mode="work")
        req2 = store.start_request(
            scope_kind="session",
            scope_id="s-p15-pem",
            request_kind="work_prompt",
            request_id="req-p15-pem",
        )
        _, pem_msg_pos = store.record_message(
            "s-p15-pem",
            speaker="user",
            text="placeholder",
            parent_context=req2.telemetry_parent,
        )
        pem_ms_pos = store.record_model_started(
            "s-p15-pem",
            role="local",
            turn_id="t-pem",
            model_call_id="mc-pem",
            attempt_no=1,
            model_input={"messages": [{"type": "human", "content": "placeholder"}]},
            sent_http_json={},
            parent_context=req2.telemetry_parent,
        )
        pem_mf_pos = store.record_model_finished(
            "s-p15-pem",
            role="local",
            turn_id="t-pem",
            model_call_id="mc-pem",
            attempt_no=1,
            status="ok",
            elapsed_ns=800_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            thinking="placeholder",
            output={"content": "placeholder"},
            extra_metrics={"active_gpu_time_ns": 10_000_000_000, "gpu_complete": False},
            parent_context=req2.telemetry_parent,
        )
        pem_tf_pos = store.record_tool_finished(
            "s-p15-pem",
            call_id="c-pem",
            name="host.now_resources",
            args={"host": "198.51.100.77"},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-20T12:00:00Z", "warnings": [], "truncated": False},
            wire_str="placeholder",
            role="local",
            turn_id="t-pem",
            parent_context=req2.telemetry_parent,
        )
        pem_add_pos = store.record_add_step(
            scope_kind="session",
            scope_id="s-p15-pem",
            step="preflight",
            outcome="ok",
            details={"host": "198.51.100.77"},
            parent_context=req2.telemetry_parent,
        )
        store.finish_request(req2.request_id, outcome="answered")

        # Directly inject raw PEM private key blocks + explicit private-key dict keys into SQLite payloads
        pem_block = (
            "-----BEGIN OPENSSH PRIVATE KEY-----\n"
            "b3BlbnNzaC1rZXktdjEAAAAAClNVUEVSX1NFQ1JFVFRFU1Q=\n"
            "-----END OPENSSH PRIVATE KEY-----"
        )
        with engine.begin() as conn:
            updates = {
                pem_msg_pos.event_id: {
                    "public_kind": "message",
                    "message_id": "msg-pem-1",
                    "speaker": "user",
                    "text": f"Check 198.51.100.77 /etc/nginx/nginx.conf {pem_block}",
                },
                pem_ms_pos.event_id: {
                    "attempt_no": 1,
                    "input": {
                        "messages": [
                            {
                                "type": "human",
                                "content": f"Prompt 198.51.100.77 {pem_block}",
                                "conn-ssh-key": "RAW_CONN_SSH_KEY_SECRET",
                            }
                        ]
                    },
                    "sent_http_json": {},
                },
                pem_mf_pos.event_id: {
                    "attempt_no": 1,
                    "status": "ok",
                    "elapsed_ns": 800_000_000,
                    "expected_tool": True,
                    "format_valid": True,
                    "thinking": f"Inspecting 198.51.100.77 key={pem_block}",
                    "output": {
                        "content": f"Output 198.51.100.77 {pem_block}",
                        "private_key": "RAW_PRIVATE_KEY_SECRET",
                    },
                    "active_gpu_time_ns": 10_000_000_000,
                    "gpu_complete": False,
                },
                pem_tf_pos.event_id: {
                    "name": "host.now_resources",
                    "args": {"host": "198.51.100.77", "ssh_key": "RAW_SSH_KEY_SECRET"},
                    "outcome": "ok",
                    "executed": True,
                    "result": {
                        "data": [{"path": "/etc/nginx/nginx.conf", "raw": pem_block}],
                        "observed_at": "2026-10-20T12:00:00Z",
                        "warnings": [],
                        "truncated": False,
                    },
                    "wire_str": f"wire 198.51.100.77 {pem_block}",
                },
                pem_add_pos.event_id: {
                    "step": "preflight",
                    "outcome": "ok",
                    "host": "198.51.100.77",
                    "conn-ssh-key": "RAW_ADD_STEP_KEY_SECRET",
                    "note": f"note {pem_block}",
                },
            }
            for eid, new_payload in updates.items():
                conn.execute(
                    text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                    {"p": json.dumps(new_payload, ensure_ascii=False), "eid": eid},
                )

        eval_cfg = build_stand_config(db_url=f"sqlite:///{db_path}", tracing_enabled=False)
        app = create_app(engine=engine, journal=store, config=eval_cfg)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Verify Trace 1 rich structured fields & task_digest
            r1 = await client.get(f"/api/operator/traces/{req1.trace_id}")
            assert r1.status_code == 200
            assert r1.headers["cache-control"] == "no-store"
            d1 = r1.json()
            by_id = {s["event_id"]: s for s in d1["steps"]}

            # model.started (input.messages normalized type -> role + sent_http_json fallback)
            assert by_id[ms1_pos.event_id]["model_input_messages"] == [
                {"type": "system", "role": "system", "content": "SYS_PROMPT_INSPECTOR"},
                {"type": "human", "role": "user", "content": "Inspect host 10.20.30.40"},
            ]
            assert by_id[ms2_pos.event_id]["model_input_messages"] == [
                {"role": "system", "content": "SYS_CURATOR"},
                {"role": "user", "content": "Собери карточку для 10.20.30.40"},
            ]

            # model.finished (thinking + model_output + mdv first_problem join!)
            assert by_id[mf1_pos.event_id]["thinking"] == "Проверяю железо на 10.20.30.40 через insp.hardware"
            assert by_id[mf1_pos.event_id]["model_output"]["done_reason"] == "stop"
            assert by_id[mf1_pos.event_id]["model_output"]["ollama_tool_calls"][0]["function"]["name"] == "insp.hardware"
            assert by_id[mf2_pos.event_id]["format_valid"] is False
            assert by_id[mf2_pos.event_id]["first_problem"] == fp_obj

            # tool.started / tool.finished / tool.rejected
            assert by_id[ts1_pos.event_id]["tool_args"] == {"target": "10.20.30.40"}
            assert by_id[tf1_pos.event_id]["tool_args"] == {"target": "10.20.30.40"}
            assert by_id[tf1_pos.event_id]["tool_result"]["data"] == [{"cpu": 8, "ip": "10.20.30.40"}]
            assert by_id[tf1_pos.event_id]["tool_wire_str"].startswith('{"data":[{"cpu":8,"ip":"10.20.30.40"}]')
            assert by_id[terr_pos.event_id]["tool_error"] == {
                "code": "infra",
                "subcode": "timeout",
                "comment": "SSH timeout connecting to 10.20.30.40",
                "example": "Повторите запрос позже",
            }
            assert by_id[rej_pos.event_id]["tool_args"] == {"server_name": "Бухгалтерия Docker"}
            assert by_id[rej_pos.event_id]["first_problem"] == fp_obj

            # message events (question, card, assistant reply)
            assert by_id[q_pos.event_id]["message_kind"] == "question"
            assert by_id[q_pos.event_id]["message_content"]["text"] == "Подтвердить тег docker для 10.20.30.40?"
            assert by_id[q_pos.event_id]["message_content"]["options"] == ["Да", "Нет"]
            assert by_id[card_pos.event_id]["message_kind"] == "card"
            assert by_id[card_pos.event_id]["message_content"]["server_name"] == "Бухгалтерия Docker"
            assert by_id[card_pos.event_id]["message_content"]["tags"] == ["docker", "host"]
            assert by_id[card_pos.event_id]["message_content"]["revision"] == 1
            assert by_id[reply_pos.event_id]["message_kind"] == "assistant"
            assert by_id[reply_pos.event_id]["message_content"]["text"] == (
                "Сервер Бухгалтерия Docker (10.20.30.40) успешно добавлен."
            )

            # raw_payload preserved on add.step, ssh.attempt, turn.finished
            assert by_id[add_pos.event_id]["raw_payload"]["host_ip"] == "10.20.30.40"
            assert by_id[ssh_pos.event_id]["raw_payload"]["outcome"] == "timeout"
            assert by_id[tfin1_pos.event_id]["raw_payload"]["next_node"] == "curator"
            assert by_id[tfin2_pos.event_id]["first_problem"] == fp_obj

            # task_digest summary assertions
            td = d1["task_digest"]
            assert td["user_prompts"] == ["Добавь сервер 10.20.30.40 (db-prod-01.internal)"]
            assert td["questions_asked"] == ["Подтвердить тег docker для 10.20.30.40?"]
            assert len(td["cards_shown"]) == 1
            assert td["cards_shown"][0]["server_name"] == "Бухгалтерия Docker"
            assert td["final_reply"] == "Сервер Бухгалтерия Docker (10.20.30.40) успешно добавлен."
            assert td["agents_invoked"] == ["inspector", "curator"]
            assert td["tools_invoked_count"] == 2  # c1 (started+finished once) + c-err (rejected excluded!)
            assert td["model_calls_count"] == 2  # mc-1#1 + mc-2#1
            assert td["format_retries_count"] == 1  # deduplicated per turn-2
            assert td["errors_count"] == 3  # tool.rejected + tool.finished(error) + ssh.attempt(timeout)
            assert td["total_gpu_seconds"] == pytest.approx(36.0)
            assert td["total_gpu_cost_usd"] == pytest.approx(0.005)

            # 2. Verify Trace 2 targeted PEM-only scrubbing & incomplete GPU -> None
            r2 = await client.get(f"/api/operator/traces/{req2.trace_id}")
            assert r2.status_code == 200
            for forbidden_secret in (
                "BEGIN OPENSSH PRIVATE KEY",
                "END OPENSSH PRIVATE KEY",
                "b3BlbnNzaC1rZXktdjEAAAAAClNVUEVSX1NFQ1JFVFRFU1Q=",
                "RAW_CONN_SSH_KEY_SECRET",
                "RAW_PRIVATE_KEY_SECRET",
                "RAW_SSH_KEY_SECRET",
                "RAW_ADD_STEP_KEY_SECRET",
            ):
                assert forbidden_secret not in r2.text

            d2 = r2.json()
            s2 = {s["event_id"]: s for s in d2["steps"]}
            # Non-secret stand IP & path preserved verbatim alongside [REDACTED_PRIVATE_KEY]!
            assert d2["task_digest"]["user_prompts"] == [
                "Check 198.51.100.77 /etc/nginx/nginx.conf [REDACTED_PRIVATE_KEY]"
            ]
            assert s2[pem_ms_pos.event_id]["model_input_messages"][0]["content"] == (
                "Prompt 198.51.100.77 [REDACTED_PRIVATE_KEY]"
            )
            assert s2[pem_ms_pos.event_id]["model_input_messages"][0]["conn-ssh-key"] == "[REDACTED_PRIVATE_KEY]"
            assert s2[pem_mf_pos.event_id]["thinking"] == "Inspecting 198.51.100.77 key=[REDACTED_PRIVATE_KEY]"
            assert s2[pem_mf_pos.event_id]["model_output"]["content"] == "Output 198.51.100.77 [REDACTED_PRIVATE_KEY]"
            assert s2[pem_mf_pos.event_id]["model_output"]["private_key"] == "[REDACTED_PRIVATE_KEY]"
            assert s2[pem_tf_pos.event_id]["tool_args"] == {
                "host": "198.51.100.77",
                "ssh_key": "[REDACTED_PRIVATE_KEY]",
            }
            assert s2[pem_tf_pos.event_id]["tool_result"]["data"] == [
                {"path": "/etc/nginx/nginx.conf", "raw": "[REDACTED_PRIVATE_KEY]"}
            ]
            assert s2[pem_tf_pos.event_id]["tool_wire_str"] == "wire 198.51.100.77 [REDACTED_PRIVATE_KEY]"
            assert s2[pem_add_pos.event_id]["raw_payload"]["conn-ssh-key"] == "[REDACTED_PRIVATE_KEY]"
            assert s2[pem_add_pos.event_id]["raw_payload"]["note"] == "note [REDACTED_PRIVATE_KEY]"
            assert d2["task_digest"]["total_gpu_seconds"] is None
            assert d2["task_digest"]["total_gpu_cost_usd"] is None

            # 3. Verify /overview & /requests remain STRICTLY minimized even with rich & PEM data in DB!
            ov = await client.get("/api/operator/overview")
            reqs = await client.get("/api/operator/requests")
            assert ov.status_code == 200
            assert reqs.status_code == 200
            for minimized_text in (ov.text, reqs.text):
                for forbidden in (
                    "10.20.30.40",
                    "198.51.100.77",
                    "SYS_PROMPT_INSPECTOR",
                    "Проверяю железо",
                    "Бухгалтерия Docker",
                    "BEGIN OPENSSH PRIVATE KEY",
                    "RAW_SSH_KEY_SECRET",
                ):
                    assert forbidden not in minimized_text

        await app.state.services.session_manager.shutdown()
    finally:
        engine.dispose()

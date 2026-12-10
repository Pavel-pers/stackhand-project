"""Tests for U02 append-only technical journal, concurrency, SLI SQL, and replay (U-P1-T06..T09, T12)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from stackhand.app.db import create_schema, create_sqlite_engine, normalize_utc_timestamp
from stackhand.app.journal import (
    SLI_SQL_QUERY,
    VALID_CLOSE_REASONS,
    DuplicateToolOutcomeError,
    EventConflictError,
    JournalConflictError,
    JournalEventInput,
    JournalStore,
    JournalValidationError,
    ReplayMismatchError,
    ReplayNotFoundError,
    SecretLeakageError,
)
from stackhand.app.servers import TransportCredentials


def test_u_p1_t06_concurrent_scopes_idempotent_retry_and_conflict(tmp_path: Path) -> None:
    """U-P1-T06: Concurrent appends across session & operation scopes, exact retry, modified conflict."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t06.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client")

        def worker(scope_kind: str, scope_id: str, worker_id: int, count: int) -> list[int]:
            seqs: list[int] = []
            for idx in range(count):
                pos = store.append(
                    JournalEventInput(
                        event_id=f"{scope_kind}-{scope_id}-w{worker_id}-i{idx}",
                        scope_kind=scope_kind,
                        scope_id=scope_id,
                        kind="add.step",
                        payload={"step": f"w{worker_id}", "outcome": f"ok-{idx}"},
                        ts=datetime(2026, 10, 27, 10, 0, idx, tzinfo=timezone(timedelta(hours=3))),
                    )
                )
                seqs.append(pos.seq)
            return seqs

        with ThreadPoolExecutor(max_workers=4) as pool:
            f1 = pool.submit(worker, "session", "sess-conc", 1, 20)
            f2 = pool.submit(worker, "session", "sess-conc", 2, 20)
            f3 = pool.submit(worker, "operation", "op-conc", 3, 20)
            f4 = pool.submit(worker, "operation", "op-conc", 4, 20)
            s_seqs = sorted(f1.result() + f2.result())
            o_seqs = sorted(f3.result() + f4.result())

        # Independent strictly increasing 1..40 per scope.
        assert s_seqs == list(range(1, 41))
        assert o_seqs == list(range(1, 41))

        stored_session = store.list_events(scope_kind="session", scope_id="sess-conc")
        stored_op = store.list_events(scope_kind="operation", scope_id="op-conc")
        assert [e.seq for e in stored_session] == list(range(1, 41))
        assert [e.seq for e in stored_op] == list(range(1, 41))
        # Verify +03:00 timestamp normalized to fixed-width UTC YYYY-MM-DDTHH:MM:SS.ffffffZ.
        assert stored_session[0].ts.endswith("Z")
        assert len(stored_session[0].ts) == 27

        # Exact retry with same event_id returns original position without duplicating rows.
        base_ts = "2026-10-27T11:00:00+03:00"
        original_input = JournalEventInput(
            event_id="evt-idempotent-1",
            scope_kind="session",
            scope_id="sess-conc",
            kind="add.step",
            payload={"step": "card_decision", "outcome": "confirm"},
            ts=base_ts,
        )
        pos_first = store.append(original_input)
        pos_retry = store.append(
            JournalEventInput(
                event_id="evt-idempotent-1",
                scope_kind="session",
                scope_id="sess-conc",
                kind="add.step",
                payload={"step": "card_decision", "outcome": "confirm"},
                ts="2026-10-27T08:00:00.000000Z",  # Same UTC instant!
            )
        )
        assert pos_retry == pos_first
        assert pos_retry.as_tuple() == ("session", "sess-conc", 41)
        assert len(store.list_events(scope_kind="session", scope_id="sess-conc")) == 41

        # Modified payload under same event_id raises EventConflictError without overwriting.
        with pytest.raises(EventConflictError):
            store.append(
                JournalEventInput(
                    event_id="evt-idempotent-1",
                    scope_kind="session",
                    scope_id="sess-conc",
                    kind="add.step",
                    payload={"step": "card_decision", "outcome": "decline"},
                    ts=base_ts,
                )
            )
        saved = store.get_event("evt-idempotent-1")
        assert saved.payload["outcome"] == "confirm"
        assert saved.seq == 41

        # Naive timestamp (no timezone) is rejected.
        with pytest.raises(ValueError):
            normalize_utc_timestamp("2026-10-27T10:00:00")
        with pytest.raises(JournalValidationError):
            store.append(
                JournalEventInput(
                    event_id="evt-naive-ts",
                    scope_kind="operation",
                    scope_id="op-conc",
                    kind="add.step",
                    payload={"step": "preflight", "outcome": "ok"},
                    ts=datetime(2026, 10, 27, 10, 0, 0),
                )
            )
    finally:
        engine.dispose()


def test_u_p1_t07_model_retry_nullable_tokens_and_preflight_not_sent(tmp_path: Path) -> None:
    """U-P1-T07: Network retry pairs sharing model_call_id, NULL unmeasured tokens, preflight sent=false."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t07.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")

        # Session 1: attempt 1 network failure -> attempt 2 ok reply under same model_call_id.
        store.open_session("s-retry", mode="work", ts="2026-10-27T10:00:00Z")
        req_input = {"messages": [{"role": "user", "content": "Проверь диск"}], "tools": []}
        sent_http = {"model": "qwen3", "messages": req_input["messages"], "stream": False}

        store.record_model_started(
            "s-retry",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            model_input=req_input,
            sent_http_json=sent_http,
            model="qwen3",
            model_hash="1" * 64,
            prompt_hash="2" * 64,
            input_tokens=150,
            input_length=150,
            ts="2026-10-27T10:00:01Z",
        )
        store.record_model_finished(
            "s-retry",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=1,
            status="network",
            elapsed_ns=95_000_000,
            expected_tool=True,
            format_valid=None,
            output=None,
            thinking=None,
            input_tokens=150,
            prompt_eval_count=None,
            eval_count=None,
            total_duration=None,
            load_duration=None,
            prompt_eval_duration=None,
            eval_duration=None,
            http_status=None,
            error_detail="Connection reset by peer",
            ts="2026-10-27T10:00:01.095000Z",
        )

        # Retry attempt 2 receives reply; unmeasured engine tokens remain NULL while elapsed_ns is set.
        store.record_model_started(
            "s-retry",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=2,
            model_input=req_input,
            sent_http_json=sent_http,
            model="qwen3",
            model_hash="1" * 64,
            prompt_hash="2" * 64,
            input_tokens=150,
            input_length=150,
            ts="2026-10-27T10:00:02Z",
        )
        store.record_model_finished(
            "s-retry",
            role="local",
            turn_id="t-1",
            model_call_id="mc-1",
            attempt_no=2,
            status="ok",
            elapsed_ns=210_000_000,
            expected_tool=True,
            format_valid=True,
            output={"tool_calls": [{"id": "c-1", "name": "host.now_resources", "args": {}}]},
            thinking="Проверю текущие ресурсы.",
            input_tokens=150,
            prompt_eval_count=None,
            eval_count=None,
            total_duration=None,
            gpu_ns=None,
            ts="2026-10-27T10:00:02.210000Z",
        )

        started = store.list_events(scope_kind="session", scope_id="s-retry", kind="model.started")
        finished = store.list_events(scope_kind="session", scope_id="s-retry", kind="model.finished")
        assert len(started) == 2 and len(finished) == 2
        assert {e.model_call_id for e in started + finished} == {"mc-1"}
        assert [e.attempt_no for e in started] == [1, 2]
        assert [e.attempt_no for e in finished] == [1, 2]

        ok_replies = [e for e in finished if e.payload["status"] == "ok"]
        assert len(ok_replies) == 1
        assert ok_replies[0].attempt_no == 2
        assert ok_replies[0].payload["elapsed_ns"] == 210_000_000
        assert ok_replies[0].payload["prompt_eval_count"] is None
        assert ok_replies[0].payload["eval_count"] is None
        assert ok_replies[0].payload["total_duration"] is None
        assert ok_replies[0].payload["gpu_ns"] is None

        # Failed attempt kept format_valid=None, output=None, thinking=None, and separate elapsed_ns.
        failed_attempt = finished[0]
        assert failed_attempt.payload["status"] == "network"
        assert failed_attempt.payload["format_valid"] is None
        assert failed_attempt.payload["output"] is None
        assert failed_attempt.payload["elapsed_ns"] == 95_000_000

        # Non-ok attempt cannot carry format_valid or output.
        with pytest.raises(JournalValidationError):
            store.record_model_finished(
                "s-retry",
                role="local",
                turn_id="t-2",
                model_call_id="mc-bad",
                attempt_no=1,
                status="timeout",
                elapsed_ns=120_000_000_000,
                format_valid=False,
            )

        # Duplicate physical attempt for same (session, model_call_id, attempt_no) is rejected by DB.
        with pytest.raises(JournalConflictError):
            store.record_model_finished(
                "s-retry",
                role="local",
                turn_id="t-1",
                model_call_id="mc-1",
                attempt_no=2,
                status="ok",
                elapsed_ns=215_000_000,
            )

        # Session 2: pre-send rejection model.preflight(sent=false) has ZERO model.started / model.finished.
        store.open_session("s-overflow", mode="work", ts="2026-10-27T10:05:00Z")
        store.record_model_preflight(
            "s-overflow",
            model_call_id="mc-over",
            sent=False,
            reason="context_overflow",
            input_tokens=57345,
            attempts_sent=0,
            reserve=8192,
            context_limit=65536,
            role="orchestrator",
            turn_id="t-over",
            ts="2026-10-27T10:05:01Z",
        )
        preflights = store.list_events(scope_kind="session", scope_id="s-overflow", kind="model.preflight")
        assert len(preflights) == 1
        assert preflights[0].payload["sent"] is False
        assert preflights[0].payload["reason"] == "context_overflow"
        assert preflights[0].payload["input_tokens"] == 57345
        assert preflights[0].payload["attempts_sent"] == 0
        assert store.list_events(scope_kind="session", scope_id="s-overflow", kind="model.started") == []
        assert store.list_events(scope_kind="session", scope_id="s-overflow", kind="model.finished") == []
    finally:
        engine.dispose()


def test_u_p1_t08_tool_rejections_handle_errors_single_terminal_and_sli_sql(tmp_path: Path) -> None:
    """U-P1-T08: Schema error, quota rejection, HandleErrors (infra + no-data), single terminal, SLI SQL."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t08.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client")
        sid = "s-dispatch"
        store.open_session(sid, mode="work", ts="2026-10-27T10:00:00Z")

        # 1. Schema validation error -> model.finished (format_valid linked via tool.rejected), format_valid=0.
        store.record_model_finished(
            sid,
            role="local",
            turn_id="t-schema",
            model_call_id="mc-schema",
            attempt_no=1,
            status="ok",
            elapsed_ns=100_000_000,
            expected_tool=True,
            format_valid=None,  # Linked post-hoc via tool.rejected -> model_dispatch_validations!
            output={"tool_calls": [{"id": "c-schema", "name": "host.load_profile", "args": {"window": {"start": [1]}}}]},
            run_id="run-1",
            ts="2026-10-27T10:01:00Z",
        )
        store.record_tool_rejected(
            sid,
            call_id="c-schema",
            name="host.load_profile",
            args={"window": {"start": [1], "end": "2026-10-27T09:00:00Z"}},
            reason="schema",
            format_valid=False,
            fmt_json=True,
            fmt_schema=False,
            first_problem={"path": ["window", "start"], "message": "Ожидается строка ISO 8601."},
            role="local",
            turn_id="t-schema",
            run_id="run-1",
            model_call_id="mc-schema",
            ts="2026-10-27T10:01:01Z",
        )

        # 2. Valid call rejected by quota -> format_valid=1, executed=False, zero executions.
        store.record_model_finished(
            sid,
            role="local",
            turn_id="t-quota",
            model_call_id="mc-quota",
            attempt_no=1,
            status="ok",
            elapsed_ns=110_000_000,
            expected_tool=True,
            format_valid=None,  # Linked via tool.rejected
            output={"tool_calls": [{"id": "c-quota", "name": "host.now_resources", "args": {}}]},
            run_id="run-1",
            ts="2026-10-27T10:02:00Z",
        )
        store.record_tool_rejected(
            sid,
            call_id="c-quota",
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
            run_id="run-1",
            model_call_id="mc-quota",
            ts="2026-10-27T10:02:01Z",
        )

        # 3. Executed call returning HandleError(code="infra", subcode="permission-denied").
        store.record_model_finished(
            sid,
            role="local",
            turn_id="t-infra",
            model_call_id="mc-infra",
            attempt_no=1,
            status="ok",
            elapsed_ns=120_000_000,
            expected_tool=True,
            format_valid=True,
            output={"tool_calls": [{"id": "c-infra", "name": "host.log_errors", "args": {}}]},
            run_id="run-1",
            ts="2026-10-27T10:03:00Z",
        )
        store.record_tool_started(
            sid,
            call_id="c-infra",
            name="host.log_errors",
            args={},
            role="local",
            turn_id="t-infra",
            run_id="run-1",
            model_call_id="mc-infra",
            ts="2026-10-27T10:03:01Z",
        )
        store.record_tool_finished(
            sid,
            call_id="c-infra",
            name="host.log_errors",
            args={},
            outcome="error",
            error={
                "code": "infra",
                "subcode": "permission-denied",
                "comment": "Учётка не может прочитать журнал службы.",
                "example": "Права на чтение выбранного журнала отсутствуют.",
            },
            role="local",
            turn_id="t-infra",
            run_id="run-1",
            model_call_id="mc-infra",
            ts="2026-10-27T10:03:02Z",
        )

        # 4. Executed call returning HandleError(code="no-data-for-period") (without subcode).
        store.record_model_finished(
            sid,
            role="local",
            turn_id="t-nodata",
            model_call_id="mc-nodata",
            attempt_no=1,
            status="ok",
            elapsed_ns=130_000_000,
            expected_tool=True,
            format_valid=True,
            output={"tool_calls": [{"id": "c-nodata", "name": "host.volumes_usage", "args": {}}]},
            run_id="run-1",
            ts="2026-10-27T10:04:00Z",
        )
        store.record_tool_started(
            sid,
            call_id="c-nodata",
            name="host.volumes_usage",
            args={"window": {"start": "2026-09-01T00:00:00Z", "end": "2026-09-02T00:00:00Z"}},
            role="local",
            turn_id="t-nodata",
            run_id="run-1",
            model_call_id="mc-nodata",
            ts="2026-10-27T10:04:01Z",
        )
        store.record_tool_finished(
            sid,
            call_id="c-nodata",
            name="host.volumes_usage",
            args={"window": {"start": "2026-09-01T00:00:00Z", "end": "2026-09-02T00:00:00Z"}},
            outcome="error",
            error={
                "code": "no-data-for-period",
                "comment": "За сентябрь записей нет, самая ранняя запись от 2026-10-08T00:00:00Z.",
                "example": "Запросите период начиная с 2026-10-08T00:00:00Z.",
            },
            role="local",
            turn_id="t-nodata",
            run_id="run-1",
            model_call_id="mc-nodata",
            ts="2026-10-27T10:04:02Z",
        )

        # Verify rejected events and zero executions for rejected calls.
        rejected = store.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
        started = store.list_events(scope_kind="session", scope_id=sid, kind="tool.started")
        finished = store.list_events(scope_kind="session", scope_id=sid, kind="tool.finished")
        assert len(rejected) == 2
        assert rejected[0].payload["first_problem"]["path"] == ["window", "start"]
        assert rejected[0].payload["format_valid"] is False
        assert rejected[0].payload["executed"] is False
        assert rejected[1].payload["format_valid"] is True
        assert rejected[1].payload["executed"] is False
        assert {e.call_id for e in started} == {"c-infra", "c-nodata"}
        assert {e.call_id for e in finished} == {"c-infra", "c-nodata"}
        assert finished[0].payload["error"]["code"] == "infra"
        assert finished[0].payload["error"]["subcode"] == "permission-denied"
        assert finished[1].payload["error"]["code"] == "no-data-for-period"
        assert "subcode" not in finished[1].payload["error"]

        # DB-enforced single terminal outcome across BOTH tool.finished and tool.rejected!
        with pytest.raises(DuplicateToolOutcomeError):
            store.record_tool_finished(
                sid,
                call_id="c-schema",
                name="host.load_profile",
                args={},
                outcome="error",
                error={"code": "invalid-param", "comment": "bad", "example": "fix"},
                run_id="run-1",
            )
        with pytest.raises(DuplicateToolOutcomeError):
            store.record_tool_rejected(
                sid,
                call_id="c-infra",
                reason="limit",
                format_valid=True,
                run_id="run-1",
            )
        with pytest.raises(DuplicateToolOutcomeError):
            store.record_tool_finished(
                sid,
                call_id="c-infra",
                name="host.log_errors",
                args={},
                outcome="error",
                error={"code": "infra", "subcode": "timeout", "comment": "t", "example": "e"},
                run_id="run-1",
            )

        # Also enforce single terminal outcome when run_id is NULL (e.g., orchestrator delegate).
        store.record_tool_finished(
            sid,
            call_id="delegate-1",
            name="delegate",
            args={"server-name": "Архив"},
            outcome="error",
            error={"code": "infra", "subcode": "unreachable", "comment": "Нет связи", "example": "Повторите позже"},
            run_id=None,
            ts="2026-10-27T10:04:30Z",
        )
        with pytest.raises(DuplicateToolOutcomeError):
            store.record_tool_finished(
                sid,
                call_id="delegate-1",
                name="delegate",
                args={"server-name": "Архив"},
                outcome="ok",
                result={"kind": "answer", "text": "dup"},
                run_id=None,
            )

        # HandleError validation rejects missing infra subcode and rejects subcode on non-infra.
        with pytest.raises(JournalValidationError):
            store.record_tool_finished(
                sid,
                call_id="c-bad-err-1",
                name="host.log_errors",
                args={},
                outcome="error",
                error={"code": "infra", "comment": "missing subcode", "example": "x"},
                run_id="run-1",
            )
        with pytest.raises(JournalValidationError):
            store.record_tool_finished(
                sid,
                call_id="c-bad-err-2",
                name="host.log_errors",
                args={},
                outcome="error",
                error={
                    "code": "no-data-for-period",
                    "subcode": "timeout",
                    "comment": "invalid subcode",
                    "example": "x",
                },
                run_id="run-1",
            )

        # Add network failure (should NOT alter valid_pct denominator), closures, and feedback -> run operations.md SQL!
        store.record_model_finished(
            sid,
            role="local",
            turn_id="t-net",
            model_call_id="mc-net",
            attempt_no=1,
            status="network",
            elapsed_ns=50_000_000,
            expected_tool=True,
            format_valid=None,
            ts="2026-10-27T10:05:00Z",
        )
        ans_id, _ = store.record_message(
            sid,
            speaker="assistant",
            text="Ответ инженеру",
            ts="2026-10-27T10:05:30Z",
        )
        store.close_session(sid, reason="stopped", ts="2026-10-27T10:06:00Z")
        store.record_feedback(
            sid,
            command_id="fb-1",
            message_id=ans_id,
            rating="down",
            ts="2026-10-27T10:06:10Z",
        )

        # Two more closures (one normal limit, one internal_error) + second dislike -> matches operations.md example!
        store.open_session("s-limit", mode="work", ts="2026-10-27T10:10:00Z")
        ans2, _ = store.record_message("s-limit", speaker="assistant", text="Ответ 2", ts="2026-10-27T10:10:10Z")
        store.close_session("s-limit", reason="answer_limit", ts="2026-10-27T10:10:20Z")
        store.record_feedback("s-limit", command_id="fb-2", message_id=ans2, rating="down", ts="2026-10-27T10:10:30Z")

        store.open_session("s-fail", mode="work", ts="2026-10-27T10:15:00Z")
        store.close_session("s-fail", reason="internal_error", ts="2026-10-27T10:15:20Z")

        with engine.connect() as conn:
            row = conn.execute(
                text(SLI_SQL_QUERY),
                {
                    "env": "client",
                    "from_utc": "2026-10-27T00:00:00.000000Z",
                    "to_utc": "2026-10-28T00:00:00.000000Z",
                    "close_reasons": json.dumps(sorted(VALID_CLOSE_REASONS)),
                },
            ).mappings().one()

        # 3 valid (mc-quota, mc-infra, mc-nodata) + 1 invalid (mc-schema) = 75.0% (network attempt excluded!)
        assert row["valid_pct"] == pytest.approx(75.0)
        # 2 non-internal_error out of 3 closures = 66.666...%
        assert row["completed_pct"] == pytest.approx(200.0 / 3.0)
        assert row["dislikes"] == 2

        # Missing format_valid on an ok expected_tool=True model reply marks valid_pct incomplete (NULL).
        store.record_model_finished(
            "s-limit",
            role="orchestrator",
            turn_id="t-unmarked",
            model_call_id="mc-unmarked",
            attempt_no=1,
            status="ok",
            elapsed_ns=90_000_000,
            expected_tool=True,
            format_valid=None,
            output={"content": "unmarked"},
            ts="2026-10-27T10:11:00Z",
        )
        with engine.connect() as conn:
            incomplete = conn.execute(
                text(SLI_SQL_QUERY),
                {
                    "env": "client",
                    "from_utc": "2026-10-27T00:00:00.000000Z",
                    "to_utc": "2026-10-28T00:00:00.000000Z",
                    "close_reasons": json.dumps(sorted(VALID_CLOSE_REASONS)),
                },
            ).mappings().one()
        assert incomplete["valid_pct"] is None
    finally:
        engine.dispose()


def test_u_p1_t09_replay_extraction_exact_match_and_mismatches(tmp_path: Path) -> None:
    """U-P1-T09: 45% vs 81% disk readings; exact replay extraction, mismatch rejection, pre-agent delegate."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t09.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        sid = "work-01"
        w1 = {"start": "2026-10-26T08:00:00Z", "end": "2026-10-26T09:00:00Z"}
        w2 = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}

        store.open_session(sid, mode="work", ts="2026-10-27T10:00:00Z")

        # Run 1 -> 45%
        store.record_agent_started(
            sid,
            run_id="run-1",
            parent_call_id="delegate-1",
            server_id="srv-arch",
            task="Диск за 26 октября",
            ts="2026-10-27T10:00:05Z",
        )
        store.record_tool_finished(
            sid,
            call_id="read-1",
            name="host.volumes_usage",
            args={"window": w1},
            outcome="ok",
            result={
                "data": [{"volume": "/", "used_pct": 45}],
                "period": w1,
                "warnings": [],
                "truncated": False,
            },
            role="local",
            turn_id="local-1-1",
            run_id="run-1",
            parent_call_id="delegate-1",
            model_call_id="mc-1",
            server_id="srv-arch",
            is_fixture=True,
            fixture_ref="u02.disk.1",
            ts="2026-10-27T10:00:08Z",
        )

        # Run 2 -> 81% with warning, truncated=True, is_fixture=True, fixture_ref, trace_id & span_id.
        store.record_agent_started(
            sid,
            run_id="run-2",
            parent_call_id="delegate-2",
            server_id="srv-arch",
            task="Диск за 27 октября",
            ts="2026-10-27T10:00:14Z",
        )
        store.record_tool_finished(
            sid,
            call_id="read-2",
            name="host.volumes_usage",
            args={"window": w2},
            outcome="ok",
            result={
                "data": [{"volume": "/", "used_pct": 81}],
                "period": w2,
                "warnings": ["Другие тома не вошли в сводку."],
                "truncated": True,
            },
            role="local",
            turn_id="local-2-1",
            run_id="run-2",
            parent_call_id="delegate-2",
            model_call_id="mc-2",
            server_id="srv-arch",
            is_fixture=True,
            fixture_ref="u02.disk.2",
            trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
            span_id="00f067aa0ba902b7",
            ts="2026-10-27T10:00:17Z",
        )

        # Extract second reading by (session_id, run_id, call_id) + exact name & args.
        rec2 = store.extract_replay_tool_record(
            sid,
            run_id="run-2",
            call_id="read-2",
            expected_name="host.volumes_usage",
            expected_args={"window": w2},
        )
        assert rec2.name == "host.volumes_usage"
        assert rec2.args == {"window": w2}
        assert rec2.outcome == "ok"
        assert rec2.observation == {
            "data": [{"volume": "/", "used_pct": 81}],
            "period": w2,
            "warnings": ["Другие тома не вошли в сводку."],
            "truncated": True,
        }
        assert json.loads(rec2.wire_content()) == rec2.observation
        assert rec2.is_fixture is True
        assert rec2.fixture_ref == "u02.disk.2"
        assert rec2.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
        assert rec2.span_id == "00f067aa0ba902b7"

        # Mismatched run_id -> ReplayNotFoundError; mismatched window or tool name -> ReplayMismatchError.
        with pytest.raises(ReplayNotFoundError):
            store.extract_replay_tool_record(
                sid,
                run_id="run-1",
                call_id="read-2",
                expected_name="host.volumes_usage",
                expected_args={"window": w2},
            )
        with pytest.raises(ReplayMismatchError):
            store.extract_replay_tool_record(
                sid,
                run_id="run-2",
                call_id="read-2",
                expected_name="host.volumes_usage",
                expected_args={"window": w1},
            )
        with pytest.raises(ReplayMismatchError):
            store.extract_replay_tool_record(
                sid,
                run_id="run-2",
                call_id="read-2",
                expected_name="host.load_profile",
                expected_args={"window": w2},
            )

        # Pre-agent delegate SSH infra failure lookup (run_id=None).
        store.record_tool_finished(
            sid,
            call_id="delegate-infra-fail",
            name="delegate",
            args={"server-name": "Сайт", "prompt": "Проверь CPU"},
            outcome="error",
            error={
                "code": "infra",
                "subcode": "unreachable",
                "comment": "Не удалось подключиться по SSH.",
                "example": "Проверьте доступность хоста.",
            },
            role="orchestrator",
            turn_id="orch-2",
            run_id=None,
            server_id="srv-web-down",
            ts="2026-10-27T10:00:25Z",
        )
        delegate_rec = store.extract_replay_tool_record(
            sid,
            run_id=None,
            call_id="delegate-infra-fail",
            expected_name="delegate",
            expected_args={"server-name": "Сайт", "prompt": "Проверь CPU"},
        )
        assert delegate_rec.run_id is None
        assert delegate_rec.outcome == "error"
        assert delegate_rec.error is not None
        assert delegate_rec.error["code"] == "infra"
        assert delegate_rec.error["subcode"] == "unreachable"

        with pytest.raises(ReplayNotFoundError):
            store.extract_replay_tool_record(
                sid,
                run_id="run-1",
                call_id="delegate-infra-fail",
                expected_name="delegate",
                expected_args={"server-name": "Сайт", "prompt": "Проверь CPU"},
            )
    finally:
        engine.dispose()


def test_u_p1_t12_operation_preflight_scopes_and_add_session_link(tmp_path: Path) -> None:
    """U-P1-T12: Failed & successful preflights in separate operation scopes; add session links to success."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t12.sqlite'}")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client")

        # Secret guard prevents ssh_key / conn-ssh-key in preflight event.
        with pytest.raises(SecretLeakageError):
            store.record_add_step(
                scope_kind="operation",
                scope_id="op-leak",
                step="preflight",
                outcome="failed",
                details={"conn-ip": "192.0.2.5", "conn-ssh-key": "SYNTHETIC-LEAK-KEY"},
            )

        # Failed preflight in operation scope A (no session created).
        pos_fail = store.record_add_step(
            scope_kind="operation",
            scope_id="op-preflight-a",
            step="preflight",
            outcome="auth_rejected",
            details={"conn_ip": "192.0.2.5", "conn_user": "bad-user", "reason": "SSH auth failed"},
            ts="2026-10-27T09:00:00Z",
        )
        assert pos_fail.as_tuple() == ("operation", "op-preflight-a", 1)
        assert pos_fail.public_seq is None

        # Successful preflight in operation scope B, followed by opening add session referencing B.
        pos_ok = store.record_add_step(
            scope_kind="operation",
            scope_id="op-preflight-b",
            step="preflight",
            outcome="admitted",
            details={"conn_ip": "192.0.2.5", "conn_user": "ops-user", "admission_id": "adm-1"},
            ts="2026-10-27T09:01:00Z",
        )
        assert pos_ok.as_tuple() == ("operation", "op-preflight-b", 1)

        open_pos = store.open_session(
            "add-session-1",
            mode="add",
            operation_id="op-preflight-b",
            ts="2026-10-27T09:01:05Z",
        )
        assert open_pos.as_tuple() == ("session", "add-session-1", 1)

        # Verify separate operation scopes & single session linked to op-preflight-b.
        op_a_events = store.list_events(scope_kind="operation", scope_id="op-preflight-a")
        op_b_events = store.list_events(scope_kind="operation", scope_id="op-preflight-b")
        assert len(op_a_events) == 1 and op_a_events[0].payload["outcome"] == "auth_rejected"
        assert len(op_b_events) == 1 and op_b_events[0].payload["outcome"] == "admitted"
        assert "ssh_key" not in json.dumps(op_a_events[0].payload)
        assert "ssh_key" not in json.dumps(op_b_events[0].payload)

        registry = store.list_chat_registry()
        assert [s.session_id for s in registry.sessions] == ["add-session-1"]
        assert registry.sessions[0].mode == "add"
        assert registry.sessions[0].title == "Добавление сервера"

        opened = store.list_events(scope_kind="session", scope_id="add-session-1", kind="session.opened")
        assert len(opened) == 1
        assert opened[0].operation_id == "op-preflight-b"
        assert opened[0].payload["operation_id"] == "op-preflight-b"

        # Also verify server.deleted records cleanly in its own operation scope.
        del_pos = store.record_server_deleted(
            "op-delete-1",
            server_id="srv-retired-1",
            server_name="Архив",
            host_reachable=False,
            cleanup_outcome="host_unreachable",
            residual=["telegraf-config"],
            warning="Хост недоступен: логгеры остались на сервере.",
            ts="2026-10-27T09:10:00Z",
        )
        assert del_pos.as_tuple() == ("operation", "op-delete-1", 1)
        del_events = store.list_events(scope_kind="operation", scope_id="op-delete-1", kind="server.deleted")
        assert len(del_events) == 1
        assert del_events[0].server_id == "srv-retired-1"
        assert del_events[0].payload["host_reachable"] is False
    finally:
        engine.dispose()


def test_journal_secret_guard_blocks_ssh_keys_and_pem_blocks() -> None:
    """Secret guard rejects SecretStr, TransportCredentials, secret keys, and PEM blocks."""
    engine = create_sqlite_engine("sqlite://")
    try:
        create_schema(engine)
        store = JournalStore(engine)
        creds = TransportCredentials(ip="192.0.2.1", user="ops", _ssh_key=SecretStr("SECRET"))

        for bad_payload in (
            {"step": "preflight", "outcome": "fail", "nested": {"ssh_key": "abc"}},
            {"step": "preflight", "outcome": "fail", "secret": SecretStr("abc")},
            {"step": "preflight", "outcome": "fail", "creds": creds},
            {
                "step": "preflight",
                "outcome": "fail",
                "detail": "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC\n-----END OPENSSH PRIVATE KEY-----",
            },
        ):
            with pytest.raises(SecretLeakageError):
                store.append(
                    JournalEventInput(
                        scope_kind="operation",
                        scope_id="op-sec",
                        kind="add.step",
                        payload=bad_payload,
                    )
                )
    finally:
        engine.dispose()


def test_observation_wire_type_b_and_strict_replay_arg_types() -> None:
    """Verify Observation.wire() period/observed_at XOR rules and strict JSON bool vs int in replay."""
    engine = create_sqlite_engine("sqlite://")
    try:
        create_schema(engine)
        store = JournalStore(engine, env="eval")
        store.open_session("s-obs", mode="work", ts="2026-10-27T10:00:00Z")

        # Reject Observation.wire() containing BOTH period and observed_at, or NEITHER.
        with pytest.raises(JournalValidationError):
            store.record_tool_finished(
                "s-obs",
                call_id="c-both",
                name="host.now_resources",
                args={},
                outcome="ok",
                result={
                    "data": [{"cpu_pct": 24}],
                    "observed_at": "2026-10-27T07:00:00Z",
                    "period": {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"},
                    "warnings": [],
                    "truncated": False,
                },
                run_id="run-1",
            )
        with pytest.raises(JournalValidationError):
            store.record_tool_finished(
                "s-obs",
                call_id="c-neither",
                name="host.now_resources",
                args={},
                outcome="ok",
                result={"data": [{"cpu_pct": 24}], "warnings": [], "truncated": False},
                run_id="run-1",
            )

        # Valid type B handle with observed_at and integer arg max_lines=1.
        store.record_tool_finished(
            "s-obs",
            call_id="c-excerpt",
            name="host.log_excerpt",
            args={
                "filter": "ERR",
                "max_lines": 1,
                "path": "/var/log/syslog",
                "window": {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"},
            },
            outcome="ok",
            result={
                "data": [{"source": "/var/log/syslog", "lines": []}],
                "observed_at": "2026-10-27T07:00:00Z",
                "warnings": [],
                "truncated": False,
            },
            run_id="run-1",
        )

        # Replay rejects True vs 1 even though Python considers True == 1.
        with pytest.raises(ReplayMismatchError):
            store.extract_replay_tool_record(
                "s-obs",
                run_id="run-1",
                call_id="c-excerpt",
                expected_name="host.log_excerpt",
                expected_args={
                    "filter": "ERR",
                    "max_lines": True,
                    "path": "/var/log/syslog",
                    "window": {"start": "2026-10-27T06:00:00Z", "end": "2026-10-27T07:00:00Z"},
                },
            )
    finally:
        engine.dispose()

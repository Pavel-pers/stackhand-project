"""Tests for U05 public chat history, feedback, DB-unavailable fallback, and examples (U-P1-T10..T11)."""

from __future__ import annotations

import json
import logging
from io import StringIO
from pathlib import Path

import pytest
from sqlalchemy import text

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.examples import run_journal_and_replay_example, run_server_projections_example
from stackhand.app.journal import (
    INTERNAL_ERROR_USER_MESSAGE,
    DuplicateSessionEventError,
    FeedbackConflictError,
    JournalNotFoundError,
    JournalStore,
    JournalValidationError,
)


def test_u_p1_t10_archive_registry_feedback_idempotency_and_reopen(tmp_path: Path) -> None:
    """U-P1-T10: Closed add & work chats, idempotent feedback, interrupted chat, full DB reopen."""
    db_file = tmp_path / "u_p1_t10.sqlite"
    db_url = f"sqlite:///{db_file}"
    thinking_marker = "PRIVATE-THINKING-DO-NOT-SHOW-88c1"

    engine = create_sqlite_engine(db_url)
    try:
        create_schema(engine)
        store = JournalStore(engine, env="client")

        # 1. Closed `add` session with shown question, shown card revision snapshot, status, and close reason.
        store.open_session("s-add", mode="add", operation_id="op-add-1", ts="2026-10-27T09:00:00Z")
        store.record_status("s-add", text="Осматриваю сервер…", can_stop=True, ts="2026-10-27T09:00:02Z")
        store.record_question(
            "s-add",
            wait_id="w-q1",
            text="Путь /backup пуст, дампы найдены в /mnt/nas/pg. Это каталог бэкапов?",
            options=["Да, это NAS", "Нет, другой путь"],
            role="inspector",
            turn_id="insp-1",
            ts="2026-10-27T09:00:05Z",
        )
        store.record_message("s-add", speaker="user", text="Да, это NAS", ts="2026-10-27T09:00:10Z")
        store.record_card(
            "s-add",
            wait_id="w-card-1",
            revision=2,
            card={
                "server-name": "Сервер 1С",
                "short-desc": "Сервер баз 1С и резервных копий",
                "tags": ["host", "unsupported:1c"],
                "tags-short-desc": {
                    "host": "Linux-сервер 1С",
                    "unsupported:1c": "Кластер 1С вне базового тулкита",
                },
            },
            consent_text="Подтверждая карточку, вы разрешаете установку логгеров для профиля host.",
            operation_id="op-add-1",
            ts="2026-10-27T09:00:20Z",
        )
        store.record_status("s-add", text="Устанавливаю логгеры…", can_stop=False, ts="2026-10-27T09:00:25Z")
        store.record_message(
            "s-add",
            speaker="system",
            text="Сервер добавлен",
            step="commit",
            close_reason="added",
            ts="2026-10-27T09:00:40Z",
        )
        store.close_session("s-add", reason="added", ts="2026-10-27T09:00:41Z")

        # 2. Closed `work` session with transient status, model thinking, assistant answer, and follow-up.
        store.open_session("s-work", mode="work", ts="2026-10-27T10:00:00Z")
        user_msg_1, p_u1 = store.record_message(
            "s-work",
            speaker="user",
            text="Проверь загрузку диска вчера",
            message_id="msg-u1",
            ts="2026-10-27T10:00:01Z",
        )
        assert p_u1.public_seq == 1
        p_st = store.record_status(
            "s-work",
            text="Опрашиваю сервер…",
            can_stop=True,
            ts="2026-10-27T10:00:02Z",
        )
        assert p_st.public_seq == 2
        store.record_model_finished(
            "s-work",
            role="orchestrator",
            turn_id="orch-1",
            model_call_id="mc-work-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=150_000_000,
            expected_tool=True,
            format_valid=True,
            output={"tool_calls": [{"id": "ans-1", "name": "answer-user", "args": {"text": "Занято 45 %."}}]},
            thinking=thinking_marker,
            ts="2026-10-27T10:00:03Z",
        )
        ans_msg_id, p_a1 = store.record_message(
            "s-work",
            speaker="assistant",
            text="Занято 45 %.",
            message_id="msg-a1",
            role="orchestrator",
            turn_id="orch-1",
            model_call_id="mc-work-1",
            ts="2026-10-27T10:00:04Z",
        )
        assert p_a1.public_seq == 3
        # Follow-up user prompt must NOT change the chat's registry title.
        store.record_message("s-work", speaker="user", text="А за неделю?", ts="2026-10-27T10:00:10Z")
        store.close_session("s-work", reason="answer_limit", ts="2026-10-27T10:00:20Z")

        # Duplicate close on an already closed session is rejected by DB partial unique index.
        with pytest.raises(DuplicateSessionEventError):
            store.close_session("s-work", reason="stopped", ts="2026-10-27T10:00:21Z")

        # Feedback delivered twice with identical command_id -> single record, deduplicated on 2nd call.
        fb1 = store.record_feedback(
            "s-work",
            command_id="cmd-fb-1",
            message_id=ans_msg_id,
            rating="down",
            comment="Хотелось бы видеть все тома.",
            ts="2026-10-27T10:01:00Z",
        )
        fb2 = store.record_feedback(
            "s-work",
            command_id="cmd-fb-1",
            message_id=ans_msg_id,
            rating="down",
            comment="Хотелось бы видеть все тома.",
            ts="2026-10-27T10:01:05Z",
        )
        assert fb1.deduplicated is False
        assert fb2.deduplicated is True
        assert fb2.record.event_id == fb1.record.event_id
        assert fb2.position == fb1.position

        # Same command_id with changed rating -> FeedbackConflictError.
        with pytest.raises(FeedbackConflictError):
            store.record_feedback(
                "s-work",
                command_id="cmd-fb-1",
                message_id=ans_msg_id,
                rating="up",
                comment="Хотелось бы видеть все тома.",
                ts="2026-10-27T10:01:06Z",
            )

        # Feedback targeting a non-assistant message or wrong session is rejected.
        with pytest.raises(JournalValidationError):
            store.record_feedback("s-work", command_id="cmd-fb-user", message_id=user_msg_1, rating="up")
        with pytest.raises(JournalNotFoundError):
            store.record_feedback("s-add", command_id="cmd-fb-wrong-sess", message_id=ans_msg_id, rating="up")

        # 3. Third session interrupted before session.closed (and a fresh empty work chat check).
        store.open_session("s-interrupted", mode="work", ts="2026-10-27T11:00:00Z")
        store.record_message("s-interrupted", speaker="user", text="Что с CPU сейчас?", ts="2026-10-27T11:00:01Z")
        store.record_status("s-interrupted", text="Подключаюсь…", can_stop=True, ts="2026-10-27T11:00:02Z")

        store.open_session("s-empty-work", mode="work", ts="2026-10-27T11:30:00Z")
    finally:
        engine.dispose()

    # Reopen SQLite from scratch with a brand-new engine to prove durability!
    reopened_engine = create_sqlite_engine(db_url)
    try:
        reopened = JournalStore(reopened_engine, env="client")

        # Chat registry: newest to oldest, correct titles, includes interrupted sessions.
        registry = reopened.list_chat_registry(active_session_id=None)
        assert registry.active_session_id is None
        assert [row.to_public_dict() for row in registry.sessions] == [
            {"session_id": "s-empty-work", "mode": "work", "title": "Новый чат"},
            {"session_id": "s-interrupted", "mode": "work", "title": "Что с CPU сейчас?"},
            {"session_id": "s-work", "mode": "work", "title": "Проверь загрузку диска вчера"},
            {"session_id": "s-add", "mode": "add", "title": "Добавление сервера"},
        ]

        # When an active_session_id is provided, it appears once at the front.
        active_reg = reopened.list_chat_registry(active_session_id="s-work")
        assert active_reg.active_session_id == "s-work"
        assert active_reg.sessions[0].session_id == "s-work"
        assert len(active_reg.sessions) == 4

        # `add` archive shows question + shown card revision 2 snapshot + added outcome, NO status.
        add_archive = reopened.get_session_archive("s-add")
        assert add_archive.mode == "add"
        assert add_archive.pending is None
        assert add_archive.can_stop is False
        assert add_archive.current_status is None
        assert add_archive.closed == {"kind": "closed", "reason": "added"}
        assert [e.event_type for e in add_archive.events] == ["question", "message", "card", "message", "closed"]
        # Cursor gaps where statuses (public_seq 1 and 5) occurred!
        assert [e.seq for e in add_archive.events] == [2, 3, 4, 6, 7]
        assert add_archive.cursor == 7

        q_event = add_archive.events[0].data
        assert q_event["wait_id"] == "w-q1"
        assert q_event["options"] == ["Да, это NAS", "Нет, другой путь"]
        card_event = add_archive.events[2].data
        assert card_event["wait_id"] == "w-card-1"
        assert card_event["revision"] == 2
        assert card_event["server_name"] == "Сервер 1С"
        assert card_event["tags"] == ["host", "unsupported:1c"]
        assert "host" in card_event["consent_text"]

        # `work` archive shows messages & answer_limit outcome, NO status and NO thinking.
        work_archive = reopened.get_session_archive("s-work")
        assert work_archive.closed == {"kind": "closed", "reason": "answer_limit"}
        assert [e.event_type for e in work_archive.events] == ["message", "message", "message", "closed"]
        assert [e.seq for e in work_archive.events] == [1, 3, 4, 5]  # gap at 2 (status)
        assert work_archive.cursor == 5
        work_json = json.dumps(work_archive.to_public_dict(), ensure_ascii=False)
        assert thinking_marker not in work_json
        assert "Опрашиваю сервер…" not in work_json

        # Separate feedback store has exactly 1 record linked to msg-a1.
        fb_rows = reopened.list_feedback("s-work")
        assert len(fb_rows) == 1
        assert fb_rows[0].message_id == "msg-a1"
        assert fb_rows[0].command_id == "cmd-fb-1"
        assert fb_rows[0].rating == "down"

        # Interrupted session preserves saved prompt with closed=None (NO fabricated close reason).
        interrupted = reopened.get_session_archive("s-interrupted")
        assert interrupted.closed is None
        assert interrupted.pending is None
        assert interrupted.can_stop is False
        assert interrupted.current_status is None
        assert [e.event_type for e in interrupted.events] == ["message"]
        assert interrupted.events[0].data["text"] == "Что с CPU сейчас?"
        assert interrupted.cursor == 2  # includes transient status at public_seq=2

        # SSE-ready public stream listing includes status when include_status=True.
        stream = reopened.list_public_events("s-work", after_seq=1, include_status=True)
        assert [(e.seq, e.event_type) for e in stream] == [
            (2, "status"),
            (3, "message"),
            (4, "message"),
            (5, "closed"),
        ]
    finally:
        reopened_engine.dispose()


def test_u_p1_t11_system_error_db_available_and_fallback_json_log(tmp_path: Path) -> None:
    """U-P1-T11: system.error persisted when DB available; JSON fallback log (without secrets) when DB fails."""
    db_file = tmp_path / "u_p1_t11.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")

    log_buf = StringIO()
    fallback_logger = logging.getLogger(f"stackhand.test.fallback.{tmp_path.name}")
    fallback_logger.setLevel(logging.ERROR)
    fallback_logger.propagate = False
    handler = logging.StreamHandler(log_buf)
    fallback_logger.addHandler(handler)

    try:
        create_schema(engine)
        store = JournalStore(engine, env="client", fallback_logger=fallback_logger)

        # 1. DB available -> persists system.error, user message, and session.closed(internal_error).
        store.open_session("s-ok-db", mode="work", ts="2026-10-27T12:00:00Z")
        ok_outcome = store.record_system_error_safe(
            scope_kind="session",
            scope_id="s-ok-db",
            step="handle.execute",
            detail="Unhandled RuntimeError in host.volumes_usage",
            exception_type="RuntimeError",
            ts="2026-10-27T12:00:05Z",
        )
        assert ok_outcome.persisted is True
        assert ok_outcome.logged_to_fallback is False
        assert ok_outcome.user_message == INTERNAL_ERROR_USER_MESSAGE
        assert ok_outcome.close_reason == "internal_error"
        assert log_buf.getvalue() == ""

        err_events = store.list_events(scope_kind="session", scope_id="s-ok-db", kind="system.error")
        assert len(err_events) == 1
        assert err_events[0].payload["step"] == "handle.execute"
        assert "RuntimeError" in err_events[0].payload["detail"]

        archive = store.get_session_archive("s-ok-db")
        assert archive.closed == {"kind": "closed", "reason": "internal_error"}
        assert archive.events[0].data["speaker"] == "system"
        assert archive.events[0].data["text"] == INTERNAL_ERROR_USER_MESSAGE

        # 2. DB write failure (drop journal_events to simulate real SQLite write outage).
        with engine.begin() as conn:
            conn.execute(text("DROP VIEW ev"))
            conn.execute(text("DROP TABLE feedback_records"))
            conn.execute(text("DROP TABLE model_dispatch_validations"))
            conn.execute(text("DROP TABLE journal_events"))

        canary_pem_secret = "CANARY-PEM-BODY-991a"
        canary_field_secret = "CANARY-FIELD-KEY-774b"
        fail_outcome = store.record_system_error_safe(
            scope_kind="session",
            scope_id="s-broken-db",
            step="server.commit",
            detail=(
                "SQLite commit failed; raw=-----BEGIN OPENSSH PRIVATE KEY-----\n"
                f"{canary_pem_secret}\n"
                "-----END OPENSSH PRIVATE KEY-----"
            ),
            exception_type="OperationalError",
            needs_reconciliation=True,
            context={
                "operation_id": "op-commit-99",
                "conn-ssh-key": canary_field_secret,
            },
            ts="2026-10-27T12:05:00Z",
        )
        assert fail_outcome.persisted is False
        assert fail_outcome.logged_to_fallback is True
        assert fail_outcome.user_message == INTERNAL_ERROR_USER_MESSAGE
        assert fail_outcome.close_reason == "internal_error"
        assert fail_outcome.storage_error is not None

        raw_lines = [line for line in log_buf.getvalue().splitlines() if line.strip()]
        assert len(raw_lines) == 1
        assert canary_pem_secret not in raw_lines[0]
        assert canary_field_secret not in raw_lines[0]

        parsed = json.loads(raw_lines[0])
        assert parsed["event"] == "system.error.fallback"
        assert parsed["step"] == "server.commit"
        assert parsed["scope_id"] == "s-broken-db"
        assert parsed["outcome"] == "internal_error"
        assert parsed["reason_code"] == "storage_unavailable"
        assert parsed["needs_reconciliation"] is True
        assert parsed["fallback"] is True
        assert "seq" not in parsed
        assert "context" not in parsed
        assert "detail" not in parsed
        assert "user_message" not in parsed
    finally:
        fallback_logger.removeHandler(handler)
        engine.dispose()

    # 3. Also test real read-only SQLite file (chmod 0o444) write failure triggers JSON fallback cleanly.
    ro_file = tmp_path / "readonly_t11.sqlite"
    ro_engine = create_sqlite_engine(f"sqlite:///{ro_file}")
    create_schema(ro_engine)
    ro_engine.dispose()

    ro_buf = StringIO()
    ro_logger = logging.getLogger(f"stackhand.test.fallback.ro.{tmp_path.name}")
    ro_logger.setLevel(logging.ERROR)
    ro_logger.propagate = False
    ro_handler = logging.StreamHandler(ro_buf)
    ro_logger.addHandler(ro_handler)

    ro_file.chmod(0o444)
    ro_engine2 = create_sqlite_engine(f"sqlite:///{ro_file}")
    try:
        ro_store = JournalStore(ro_engine2, env="client", fallback_logger=ro_logger)
        ro_outcome = ro_store.record_system_error_safe(
            scope_kind="session",
            scope_id="s-ro",
            step="journal.write",
            detail="Attempted write to read-only SQLite file",
            exception_type="OperationalError",
        )
        assert ro_outcome.persisted is False
        assert ro_outcome.logged_to_fallback is True
        assert ro_outcome.user_message == INTERNAL_ERROR_USER_MESSAGE
        ro_parsed = json.loads(ro_buf.getvalue().strip())
        assert ro_parsed["step"] == "journal.write"
        assert ro_parsed["scope_id"] == "s-ro"
    finally:
        ro_logger.removeHandler(ro_handler)
        ro_engine2.dispose()
        ro_file.chmod(0o644)


def test_executable_examples_module() -> None:
    """Verify stackhand.app.examples runs cleanly and passes all contract assertions."""
    u01 = run_server_projections_example()
    u02 = run_journal_and_replay_example()
    assert u01["same_name_count"] == 2
    assert u01["canaries_leaked"] == 0
    assert u02["replayed_used_pct"] == 81
    assert u02["sli"] == {"valid_pct": 100.0, "completed_pct": 100.0, "dislikes": 0}

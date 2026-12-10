"""Executable U-P1 contract examples for downstream peer groups (A, H, I, E) and U-P2.

Run via:
    .venv/bin/python -m stackhand.app.examples

Demonstrates without external hosts, Ollama, or Phoenix:
1. Two same-name servers with distinct canonical IPs (IPv4 + IPv6) and canary SSH keys:
   all U01 role/API projections, CardDraft dual formats (U03 snake_case & A02 hyphenated),
   strict column-level SQL verification (ssh_key fetched ONLY in transport query), and
   zero canary leakage across projections, validation errors, SQL logs, and model inputs.
2. U02/U05 journal write/read across operation and session scopes: pre-chat preflight,
   45% vs 81% disk-usage replay extraction with warnings/truncated/fixture/trace_id/span_id,
   mismatched run/window rejection, chat registry/archive projection, and operations.md SLI SQL.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from io import StringIO
from typing import Any

from sqlalchemy import text

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import (
    SLI_SQL_QUERY,
    VALID_CLOSE_REASONS,
    JournalStore,
    ReplayMismatchError,
    ReplayNotFoundError,
)
from stackhand.app.servers import (
    CardDraft,
    ServerNotFoundError,
    ServerRepository,
    ServerValidationError,
    build_confirmation_card,
    build_inspector_projection,
    validate_server_form,
)


class _SqlStatementCapture(logging.Handler):
    """Capture SQL statements emitted by SQLAlchemy's engine logger."""

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.statements: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if msg:
            self.statements.append(msg)


def run_server_projections_example() -> dict[str, Any]:
    """Run reproducible U01 demonstration with two same-name servers and canary keys."""
    engine = create_sqlite_engine("sqlite://")
    create_schema(engine)
    repo = ServerRepository(engine)

    canary_key_a = "SYNTHETIC-EXAMPLE-KEY-CAFE-A-91f0"
    canary_key_b = "SYNTHETIC-EXAMPLE-KEY-CAFE-B-44c2"
    canary_form_key = "SYNTHETIC-EXAMPLE-FORM-KEY-88d7"

    # 1. Create two install intents sharing the same human name ("Сервер кафе") but distinct IPs.
    intent_a = repo.create_install_intent(
        operation_id="op-cafe-a",
        session_id="add-cafe-a",
        card_revision=1,
        manifest_version="toolkit-1.0.0",
        conn_ip="192.0.2.11",
        conn_user="ops-cafe-a",
        ssh_key=canary_key_a,
        server_name="Сервер кафе",
        short_desc="Сайт меню и заказов кафе",
        full_desc="Nginx обслуживает публичный сайт меню и API заказов в /var/www/cafe.",
        tags=["host", "web"],
        tags_short_desc={"host": "Linux-сервер сайта кафе", "web": "Nginx сайт меню"},
        tags_full_desc={
            "host": "Ubuntu 24.04 LTS, 4 vCPU, 8 GiB RAM, диск / 80 GiB.",
            "web": "Nginx 1.24, TLS-сертификат для cafe.example, access/error логи в /var/log/nginx.",
        },
        inspected_on=date(2026, 12, 7),
    )
    intent_b = repo.create_install_intent(
        operation_id="op-cafe-b",
        session_id="add-cafe-b",
        card_revision=2,
        manifest_version="toolkit-1.0.0",
        conn_ip="2001:0db8:0000:0000:0000:0000:0000:0012",  # Canonicalizes to 2001:db8::12
        conn_user="ops-cafe-b",
        ssh_key=canary_key_b,
        server_name="Сервер кафе",
        short_desc="Контейнеры обмена и база кафе",
        full_desc="Docker-контейнеры синхронизации с кассой и локальная PostgreSQL 16.",
        tags=["host", "docker", "unsupported:db"],
        tags_short_desc={
            "host": "Linux-сервер обмена кафе",
            "docker": "Контейнеры синхронизации кассы",
            "unsupported:db": "Локальная СУБД PostgreSQL вне тулкита",
        },
        tags_full_desc={
            "host": "Debian 12, 8 vCPU, 16 GiB RAM, отдельный том /var/lib/postgresql.",
            "docker": "Docker Engine 27, контейнеры sync-worker и queue-bridge.",
            "unsupported:db": "PostgreSQL 16 на порту 5432, обслуживается базовыми ручками host.",
        },
        inspected_on=date(2026, 12, 7),
    )

    # Intents are invisible before ready-gated commit.
    assert repo.list_servers_public() == []
    try:
        repo.get_server_public(intent_a.server_id)
    except ServerNotFoundError:
        pass
    else:
        raise AssertionError("Uncommitted install intent leaked into get_server_public")

    # Commit both intents after installer reports ready.
    receipt_a = repo.commit_server_from_intent("op-cafe-a", intent_a.server_id, ready_verified=True)
    receipt_b = repo.commit_server_from_intent("op-cafe-b", intent_b.server_id, ready_verified=True)
    assert receipt_b.ip == "2001:db8::12"

    reconcile_a = repo.reconcile_commit("op-cafe-a", intent_a.server_id)
    assert reconcile_a.status == "owned_committed"
    assert reconcile_a.manifest_version == "toolkit-1.0.0"

    # 2. Capture SQL statements across all non-transport projections vs transport-only query.
    sql_logger = logging.getLogger("sqlalchemy.engine")
    prev_level = sql_logger.level
    capture = _SqlStatementCapture()
    sql_logger.setLevel(logging.INFO)
    sql_logger.addHandler(capture)
    try:
        orch = repo.list_orchestrator_projections()
        target_b = repo.resolve_server_for_delegate("Сервер кафе", "2001:0db8::0012")
        local_b = repo.get_local_agent_projection(target_b.server_id)
        public_list = repo.list_servers_public()
        public_detail_b = repo.get_server_public(target_b.server_id)

        form = validate_server_form(
            {
                "conn-ip": "192.0.2.99",
                "conn-user": "inspector-user",
                "conn-ssh-key": canary_form_key,
                "description": "Новый сервер отчётности",
            }
        )
        inspector_input = build_inspector_projection(form)
        curator_input = repo.build_curator_projection(
            {
                "full-desc": "Новый сервер отчётности на Ubuntu 24.04.",
                "tags": ["host"],
                "tags-full-desc": {"host": "2 vCPU, 4 GiB RAM."},
            }
        )
        card_draft = CardDraft.model_validate(
            {
                "server-name": "Сервер отчётности",
                "short-desc": "Формирование еженедельных отчётов",
                "tags": ["host"],
                "tags-short-desc": {"host": "Linux-сервер отчётности"},
            }
        )
        card_public = build_confirmation_card(card_draft)
        card_graph = card_draft.to_graph_dict()

        non_transport_sql = list(capture.statements)
        capture.statements.clear()

        # ONLY transport query selects ssh_key for the selected server.
        creds_b = repo.get_transport_credentials(target_b.server_id)
        transport_sql = list(capture.statements)
    finally:
        sql_logger.removeHandler(capture)
        sql_logger.setLevel(prev_level)

    # Validate strict column-level isolation in SQL.
    non_transport_selects = [s for s in non_transport_sql if "SELECT" in s.upper()]
    transport_selects = [s for s in transport_sql if "SELECT" in s.upper()]
    assert non_transport_selects, "Expected SELECT SQL logs for projections"
    assert all("ssh_key" not in stmt for stmt in non_transport_selects)
    assert any("ssh_key" in stmt for stmt in transport_selects)

    # Validate transport credentials return the right key and redact repr/str.
    assert creds_b.get_ssh_key() == canary_key_b
    assert canary_key_b not in repr(creds_b)

    # Validate exact projection keys.
    assert len(orch) == 2
    assert all(
        set(item.keys()) == {"server-name", "ip", "user", "tags", "short-desc", "tags-short-desc"}
        for item in orch
    )
    assert set(local_b.prompt_payload().keys()) == {"full-desc", "tags-full-desc"}
    assert set(local_b.tags) == {"host", "docker", "unsupported:db"}
    assert set(inspector_input.keys()) == {"conn-ip", "conn-user", "description"}
    assert set(curator_input.keys()) == {"artifact", "others"}
    assert all(set(o.keys()) == {"server-name", "tags", "short-desc"} for o in curator_input["others"])
    assert set(card_public.keys()) == {"server_name", "short_desc", "tags", "tags_short_desc"}
    assert set(card_graph.keys()) == {"server-name", "short-desc", "tags", "tags-short-desc"}
    assert all(set(row.keys()) == {"server_id", "server_name", "ip"} for row in public_list)
    assert set(public_detail_b.keys()) == {"server_name", "ip", "short_desc", "tags", "tags_short_desc"}

    # Validate that a malformed form with a canary key inside an invalid type does not leak the key.
    form_error_msg = ""
    try:
        validate_server_form(
            {
                "conn-ip": "192.0.2.99",
                "conn-user": "inspector-user",
                "conn-ssh-key": {"wrapped": canary_form_key},
                "description": "Bad key type",
            }
        )
    except ServerValidationError as exc:
        form_error_msg = str(exc)
    else:
        raise AssertionError("Malformed form unexpectedly validated")

    # Canary check across every non-transport output and SQL log.
    inspected_surfaces = json.dumps(
        {
            "orch": orch,
            "local": local_b.prompt_payload(),
            "inspector": inspector_input,
            "curator": curator_input,
            "card_public": card_public,
            "card_graph": card_graph,
            "public_list": public_list,
            "public_detail": public_detail_b,
            "form_error": form_error_msg,
            "creds_repr": repr(creds_b),
            "sql": non_transport_sql + transport_sql,
        },
        ensure_ascii=False,
    )
    for canary in (canary_key_a, canary_key_b, canary_form_key):
        assert canary not in inspected_surfaces, f"Canary leaked: {canary}"

    engine.dispose()
    return {
        "servers": [receipt_a.server_id, receipt_b.server_id],
        "same_name_count": len(orch),
        "non_transport_select_count": len(non_transport_selects),
        "transport_select_count": len(transport_selects),
        "canaries_leaked": 0,
    }


def run_journal_and_replay_example() -> dict[str, Any]:
    """Run reproducible U02/U05 demonstration including 45% vs 81% replay and SLI SQL."""
    engine = create_sqlite_engine("sqlite://")
    create_schema(engine)
    fallback_buf = StringIO()
    fallback_logger = logging.getLogger("stackhand.examples.fallback")
    fallback_logger.propagate = False
    handler = logging.StreamHandler(fallback_buf)
    fallback_logger.addHandler(handler)
    journal = JournalStore(engine, env="eval", fallback_logger=fallback_logger)

    # 1. Pre-chat form preflight in separate operation scopes (failed vs accepted).
    journal.record_add_step(
        scope_kind="operation",
        scope_id="op-preflight-fail",
        step="preflight",
        outcome="rejected_no_install_rights",
        details={"conn_ip": "192.0.2.50", "conn_user": "readonly"},
        ts="2026-10-27T09:58:00+00:00",
    )
    journal.record_add_step(
        scope_kind="operation",
        scope_id="op-preflight-ok",
        step="preflight",
        outcome="admitted",
        details={"conn_ip": "192.0.2.51", "conn_user": "ops"},
        ts="2026-10-27T09:59:00+00:00",
    )
    journal.open_session(
        "add-01",
        mode="add",
        operation_id="op-preflight-ok",
        ts="2026-10-27T09:59:05+00:00",
    )
    journal.close_session("add-01", reason="added", ts="2026-10-27T09:59:55+00:00")

    # 2. Work session with two host.volumes_usage readings: 45% (run-1) and 81% (run-2).
    session_id = "work-01"
    w1 = {"start": "2026-10-26T08:00:00Z", "end": "2026-10-26T09:00:00Z"}
    w2 = {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}

    journal.open_session(session_id, mode="work", ts="2026-10-27T10:00:01+00:00")
    journal.record_message(
        session_id,
        speaker="user",
        text="Сравните заполненность / за 26 и 27 октября 08:00–09:00 UTC.",
        message_id="m-user-1",
        turn_id="user-1",
        ts="2026-10-27T10:00:02+00:00",
    )
    journal.record_status(
        session_id,
        text="Опрашиваю сервер архива…",
        can_stop=True,
        code="delegate_running",
        turn_id="user-1",
        ts="2026-10-27T10:00:03+00:00",
    )

    # Run 1 -> 45%
    journal.record_agent_started(
        session_id,
        run_id="run-1",
        parent_call_id="delegate-1",
        server_id="srv-archive",
        task="Проверить заполненность / за 26 октября 08:00–09:00 UTC.",
        turn_id="local-1-1",
        ts="2026-10-27T10:00:05+00:00",
    )
    journal.record_tool_started(
        session_id,
        call_id="read-1",
        name="host.volumes_usage",
        args={"window": w1},
        role="local",
        turn_id="local-1-1",
        run_id="run-1",
        parent_call_id="delegate-1",
        model_call_id="mc-read-1",
        server_id="srv-archive",
        ts="2026-10-27T10:00:07+00:00",
    )
    journal.record_tool_finished(
        session_id,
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
        model_call_id="mc-read-1",
        server_id="srv-archive",
        is_fixture=True,
        fixture_ref="u02.disk.1",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        span_id="00f067aa0ba902b7",
        ts="2026-10-27T10:00:08+00:00",
    )

    # Run 2 -> 81% with warning, truncated=True, fixture_ref, trace_id/span_id
    journal.record_agent_started(
        session_id,
        run_id="run-2",
        parent_call_id="delegate-2",
        server_id="srv-archive",
        task="Проверить заполненность / за 27 октября 08:00–09:00 UTC.",
        turn_id="local-2-1",
        ts="2026-10-27T10:00:14+00:00",
    )
    journal.record_model_started(
        session_id,
        role="local",
        turn_id="local-2-1",
        model_call_id="mc-read-2",
        attempt_no=1,
        model_input={"messages": [{"role": "user", "content": "Проверьте том / за 27 октября."}], "tools": []},
        sent_http_json={"model": "qwen-eval", "messages": [], "stream": False},
        model="qwen-eval",
        model_hash="a" * 64,
        prompt_hash="b" * 64,
        input_tokens=112,
        input_length=112,
        run_id="run-2",
        parent_call_id="delegate-2",
        server_id="srv-archive",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        span_id="11f067aa0ba902c8",
        ts="2026-10-27T10:00:15+00:00",
    )
    journal.record_model_finished(
        session_id,
        role="local",
        turn_id="local-2-1",
        model_call_id="mc-read-2",
        attempt_no=1,
        status="ok",
        elapsed_ns=140_000_000,
        expected_tool=True,
        format_valid=True,
        output={"tool_calls": [{"id": "read-2", "name": "host.volumes_usage", "args": {"window": w2}}]},
        thinking="Выбираю host.volumes_usage за окно 27 октября.",
        model="qwen-eval",
        model_hash="a" * 64,
        prompt_hash="b" * 64,
        input_tokens=112,
        prompt_eval_count=112,
        eval_count=19,
        total_duration=135_000_000,
        run_id="run-2",
        parent_call_id="delegate-2",
        server_id="srv-archive",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        span_id="11f067aa0ba902c8",
        ts="2026-10-27T10:00:15.500000+00:00",
    )
    journal.record_tool_started(
        session_id,
        call_id="read-2",
        name="host.volumes_usage",
        args={"window": w2},
        role="local",
        turn_id="local-2-1",
        run_id="run-2",
        parent_call_id="delegate-2",
        model_call_id="mc-read-2",
        server_id="srv-archive",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        span_id="22f067aa0ba902d9",
        ts="2026-10-27T10:00:16+00:00",
    )
    journal.record_tool_finished(
        session_id,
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
        model_call_id="mc-read-2",
        server_id="srv-archive",
        is_fixture=True,
        fixture_ref="u02.disk.2",
        trace_id="4bf92f3577b34da6a3ce929d0e0e4736",
        span_id="22f067aa0ba902d9",
        ts="2026-10-27T10:00:17+00:00",
    )
    msg_id, _ = journal.record_message(
        session_id,
        speaker="assistant",
        text="По журналу дисков 26 октября том / был занят на 45 %, а 27 октября — на 81 %.",
        message_id="m-assistant-1",
        role="orchestrator",
        turn_id="final",
        ts="2026-10-27T10:00:22+00:00",
    )
    journal.close_session(session_id, reason="new_chat", ts="2026-10-27T10:00:23+00:00")
    journal.record_feedback(
        session_id,
        command_id="fb-cmd-1",
        message_id=msg_id,
        rating="up",
        ts="2026-10-27T10:00:30+00:00",
    )

    # 3. Exact replay extraction for run-2/read-2 and negative mismatch checks.
    rec = journal.extract_replay_tool_record(
        session_id,
        run_id="run-2",
        call_id="read-2",
        expected_name="host.volumes_usage",
        expected_args={"window": w2},
    )
    assert rec.observation is not None
    assert rec.observation["data"] == [{"volume": "/", "used_pct": 81}]
    assert rec.observation["truncated"] is True
    assert rec.observation["warnings"] == ["Другие тома не вошли в сводку."]
    assert rec.is_fixture is True and rec.fixture_ref == "u02.disk.2"
    assert rec.trace_id == "4bf92f3577b34da6a3ce929d0e0e4736"
    assert rec.span_id == "22f067aa0ba902d9"

    try:
        journal.extract_replay_tool_record(
            session_id, run_id="run-1", call_id="read-2", expected_name="host.volumes_usage", expected_args={"window": w2}
        )
    except ReplayNotFoundError:
        pass
    else:
        raise AssertionError("Wrong run_id was accepted for replay")

    try:
        journal.extract_replay_tool_record(
            session_id, run_id="run-2", call_id="read-2", expected_name="host.volumes_usage", expected_args={"window": w1}
        )
    except ReplayMismatchError:
        pass
    else:
        raise AssertionError("Wrong window was accepted for replay")

    # 4. Verify archive excludes status & thinking and preserves public_seq gap.
    archive = journal.get_session_archive(session_id)
    assert archive.closed == {"kind": "closed", "reason": "new_chat"}
    assert [ev.event_type for ev in archive.events] == ["message", "message", "closed"]
    assert [ev.seq for ev in archive.events] == [1, 3, 4]  # seq=2 was transient status
    assert "Выбираю host.volumes_usage" not in json.dumps(archive.to_public_dict(), ensure_ascii=False)

    registry = journal.list_chat_registry()
    assert [row.session_id for row in registry.sessions] == ["work-01", "add-01"]

    # 5. Execute the exact operations.md SLI SQL over view `ev`.
    with engine.connect() as conn:
        sli = conn.execute(
            text(SLI_SQL_QUERY),
            {
                "env": "eval",
                "from_utc": "2026-10-27T00:00:00.000000Z",
                "to_utc": "2026-10-28T00:00:00.000000Z",
                "close_reasons": json.dumps(sorted(VALID_CLOSE_REASONS)),
            },
        ).mappings().one()
    assert sli["valid_pct"] == 100.0
    assert sli["completed_pct"] == 100.0
    assert sli["dislikes"] == 0

    fallback_logger.removeHandler(handler)
    engine.dispose()
    return {
        "replayed_used_pct": rec.observation["data"][0]["used_pct"],
        "archive_event_seqs": [ev.seq for ev in archive.events],
        "registry_sessions": [row.session_id for row in registry.sessions],
        "sli": dict(sli),
    }


def main() -> None:
    u01_summary = run_server_projections_example()
    u02_summary = run_journal_and_replay_example()
    print(
        f"U01 OK: {u01_summary['same_name_count']} same-name servers, "
        f"{u01_summary['non_transport_select_count']} non-transport SELECTs (0 with ssh_key), "
        f"{u01_summary['transport_select_count']} transport SELECT, 0 canaries leaked."
    )
    print(
        f"U02/U05 OK: replay used_pct={u02_summary['replayed_used_pct']}%, "
        f"archive seqs={u02_summary['archive_event_seqs']}, "
        f"registry={u02_summary['registry_sessions']}, SLI={u02_summary['sli']}."
    )


if __name__ == "__main__":
    main()

"""Tests for U01 server storage, intents, commit reconciliation, and projections (U-P1-T01..T05)."""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.servers import (
    AmbiguousServerNameError,
    CardDraft,
    DuplicateServerIPError,
    IntentMismatchError,
    RetiredServerIdError,
    ServerDataCorruptionError,
    ServerNotFoundError,
    ServerReadError,
    ServerRepository,
    ServerValidationError,
    StorageUnavailableError,
    build_confirmation_card,
    build_inspector_projection,
    normalize_ip,
    validate_card_draft,
    validate_server_fields,
    validate_server_form,
)


class _SqlCaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.statements: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if msg:
            self.statements.append(msg)


def _sample_intent_kwargs(
    *,
    operation_id: str = "op-1",
    session_id: str = "sess-add-1",
    server_id: str | None = "srv-1",
    conn_ip: str = "192.0.2.10",
    conn_user: str = "ops",
    ssh_key: str = "SYNTHETIC-SSH-KEY-1",
    server_name: str = "Сервер сайта",
    short_desc: str = "Обслуживает публичный сайт",
    full_desc: str = "Ubuntu 24.04, Nginx, 4 vCPU, 8 GiB RAM.",
    tags: list[str] | None = None,
    tags_short_desc: dict[str, str] | None = None,
    tags_full_desc: dict[str, str] | None = None,
    manifest_version: str = "toolkit-1.0.0",
) -> dict[str, Any]:
    chosen_tags = tags if tags is not None else ["host", "web"]
    chosen_short = (
        tags_short_desc
        if tags_short_desc is not None
        else {"host": "Linux-сервер сайта", "web": "Nginx публичный сайт"}
    )
    chosen_full = (
        tags_full_desc
        if tags_full_desc is not None
        else {"host": "Ubuntu 24.04 LTS, 4 vCPU.", "web": "Nginx 1.24, логи в /var/log/nginx."}
    )
    return {
        "operation_id": operation_id,
        "session_id": session_id,
        "server_id": server_id,
        "card_revision": 1,
        "manifest_version": manifest_version,
        "conn_ip": conn_ip,
        "conn_user": conn_user,
        "ssh_key": ssh_key,
        "server_name": server_name,
        "short_desc": short_desc,
        "full_desc": full_desc,
        "tags": chosen_tags,
        "tags_short_desc": chosen_short,
        "tags_full_desc": chosen_full,
        "inspected_on": date(2026, 12, 7),
    }


def test_u_p1_t01_intent_isolation_rollback_commit_and_reconciliation(tmp_path: Path) -> None:
    """U-P1-T01: Intent invisible from independent connection before commit & after rollback; visible after commit."""
    db_file = tmp_path / "u_p1_t01.sqlite"
    db_url = f"sqlite:///{db_file}"

    writer_engine = create_sqlite_engine(db_url)
    reader_engine = create_sqlite_engine(db_url)
    try:
        create_schema(writer_engine)
        writer_repo = ServerRepository(writer_engine)
        reader_repo = ServerRepository(reader_engine)

        intent = writer_repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-install-01",
                server_id="srv-install-01",
                manifest_version="toolkit-2.1.0",
            )
        )
        assert intent.server_id == "srv-install-01"
        assert intent.status == "pending"

        # Independent connection sees neither list entry nor by-ID projection for an uncommitted intent.
        assert reader_repo.list_servers_public() == []
        assert reader_repo.list_orchestrator_projections() == []
        with pytest.raises(ServerNotFoundError):
            reader_repo.get_server_public("srv-install-01")
        with pytest.raises(ServerNotFoundError):
            reader_repo.get_local_agent_projection("srv-install-01")
        with pytest.raises(ServerNotFoundError):
            reader_repo.get_transport_credentials("srv-install-01")

        # Commit without installer ready confirmation is rejected.
        with pytest.raises(IntentMismatchError):
            writer_repo.commit_server_from_intent("op-install-01", "srv-install-01", ready_verified=False)
        assert reader_repo.list_servers_public() == []

        # Stage commit inside an explicit uncommitted transaction -> invisible to independent reader -> rollback.
        with writer_engine.connect() as conn:
            conn.info["begin_immediate"] = True
            trans = conn.begin()
            try:
                with Session(bind=conn, expire_on_commit=False) as tx_session:
                    writer_repo.commit_server_from_intent_in_session(
                        tx_session,
                        "op-install-01",
                        "srv-install-01",
                        ready_verified=True,
                    )
                    # While flushed inside uncommitted transaction, independent connection STILL sees nothing.
                    assert reader_repo.list_servers_public() == []
                    with pytest.raises(ServerNotFoundError):
                        reader_repo.get_server_public("srv-install-01")
                trans.rollback()
            finally:
                conn.info.pop("begin_immediate", None)

        # After rollback, server is still absent and reconciliation proves absence (safe to compensate).
        assert reader_repo.list_servers_public() == []
        with pytest.raises(ServerNotFoundError):
            reader_repo.get_server_public("srv-install-01")
        absent_rec = writer_repo.reconcile_commit("op-install-01", "srv-install-01")
        assert absent_rec.status == "absent"
        assert absent_rec.can_compensate is True
        assert absent_rec.needs_reconciliation is False

        # Now commit atomically after ready.
        receipt = writer_repo.commit_server_from_intent(
            "op-install-01",
            "srv-install-01",
            ready_verified=True,
        )
        assert receipt.server_id == "srv-install-01"
        assert receipt.operation_id == "op-install-01"
        assert receipt.manifest_version == "toolkit-2.1.0"

        # Independent reader immediately sees exactly one committed row and its detail projection.
        public_list = reader_repo.list_servers_public()
        assert public_list == [
            {"server_id": "srv-install-01", "server_name": "Сервер сайта", "ip": "192.0.2.10"}
        ]
        detail = reader_repo.get_server_public("srv-install-01")
        assert detail == {
            "server_name": "Сервер сайта",
            "ip": "192.0.2.10",
            "short_desc": "Обслуживает публичный сайт",
            "tags": ["host", "web"],
            "tags_short_desc": {"host": "Linux-сервер сайта", "web": "Nginx публичный сайт"},
        }

        # Independent-connection reconciliation matches exact operation_id and manifest_version.
        reconciled = writer_repo.reconcile_commit("op-install-01", "srv-install-01")
        assert reconciled.status == "owned_committed"
        assert reconciled.server_id == "srv-install-01"
        assert reconciled.operation_id == "op-install-01"
        assert reconciled.manifest_version == "toolkit-2.1.0"
        assert reconciled.can_compensate is False
        assert reconciled.needs_reconciliation is False
    finally:
        writer_engine.dispose()
        reader_engine.dispose()


def test_u_p1_t01_reconcile_foreign_operation_same_ip_and_storage_unavailable(tmp_path: Path) -> None:
    """Reconciliation never misattributes a foreign operation at the same IP or allows cleanup on outage."""
    db_file = tmp_path / "u_p1_t01_reconcile.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)

        # Two separate intents targeting the same IP before either commits.
        repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-mine",
                server_id="srv-mine",
                conn_ip="192.0.2.77",
            )
        )
        repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-foreign",
                server_id="srv-foreign",
                conn_ip="192.0.2.77",
                manifest_version="toolkit-9.0.0",
            )
        )
        # Foreign operation wins the commit.
        repo.commit_server_from_intent("op-foreign", "srv-foreign", ready_verified=True)

        # Reconciling op-mine MUST detect foreign_conflict and forbid automatic compensation.
        conflict = repo.reconcile_commit("op-mine", "srv-mine")
        assert conflict.status == "foreign_conflict"
        assert conflict.observed_server_id == "srv-foreign"
        assert conflict.observed_operation_id == "op-foreign"
        assert conflict.can_compensate is False
        assert conflict.needs_reconciliation is True

        # Reconciling wrong operation against existing server_id also returns foreign_conflict.
        wrong_op = repo.reconcile_commit("op-other", "srv-foreign")
        assert wrong_op.status == "foreign_conflict"
        assert wrong_op.can_compensate is False
        assert wrong_op.needs_reconciliation is True
    finally:
        engine.dispose()

    # Corrupt DB file to simulate storage unavailability during reconciliation.
    broken_file = tmp_path / "broken_reconcile.sqlite"
    broken_file.write_bytes(b"not a valid sqlite database")
    broken_engine = create_sqlite_engine(f"sqlite:///{broken_file}")
    try:
        broken_repo = ServerRepository(broken_engine)
        unavailable = broken_repo.reconcile_commit("op-mine", "srv-mine")
        assert unavailable.status == "storage_unavailable"
        assert unavailable.can_compensate is False
        assert unavailable.needs_reconciliation is True
    finally:
        broken_engine.dispose()


def test_u_p1_t02_canonical_ipv6_dedup_delete_and_no_id_reuse(tmp_path: Path) -> None:
    """U-P1-T02: Canonical IPv6 uniqueness across SSH users, zone-ID rejection, deletion & retired server_id."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t02.sqlite'}")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)

        # Reject IPv6 zone IDs unambiguously.
        with pytest.raises(ServerValidationError) as zone_exc:
            normalize_ip("fe80::1%eth0")
        assert zone_exc.value.code == "invalid_ip_zone_id"

        with pytest.raises(ServerValidationError) as form_zone_exc:
            validate_server_form(
                {
                    "conn-ip": "fe80::1%en0",
                    "conn-user": "ops",
                    "conn-ssh-key": "SYNTHETIC-ZONE-KEY",
                    "description": "Zone test",
                }
            )
        assert form_zone_exc.value.code == "invalid_ip_zone_id"
        assert "SYNTHETIC-ZONE-KEY" not in str(form_zone_exc.value)

        # Commit original server using expanded IPv6 notation under user ops-a.
        intent1 = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-v6-1",
                server_id="srv-v6-old",
                conn_ip="2001:0db8:0000:0000:0000:0000:0000:0001",
                conn_user="ops-a",
                server_name="Старое имя",
                short_desc="Старое описание сервера",
            )
        )
        receipt1 = repo.commit_server_from_intent("op-v6-1", intent1.server_id, ready_verified=True)
        assert receipt1.ip == "2001:db8::1"
        assert repo.check_duplicate_ip("2001:DB8::0001") is True

        # Alternative IPv6 representation under a DIFFERENT SSH account must be rejected.
        with pytest.raises(DuplicateServerIPError):
            repo.create_install_intent(
                **_sample_intent_kwargs(
                    operation_id="op-v6-dup",
                    server_id="srv-v6-dup",
                    conn_ip="2001:0DB8:0:0:0:0:0:1",
                    conn_user="ops-b",
                )
            )
        assert len(repo.list_servers_public()) == 1

        # Delete original server by exact server_id.
        deleted = repo.delete_server("srv-v6-old")
        assert deleted.server_id == "srv-v6-old"
        assert deleted.ip == "2001:db8::1"
        assert repo.list_servers_public() == []
        with pytest.raises(ServerNotFoundError):
            repo.get_server_public("srv-v6-old")

        # Retired server_id can NEVER be reused.
        with pytest.raises(RetiredServerIdError):
            repo.create_install_intent(
                **_sample_intent_kwargs(
                    operation_id="op-v6-reuse",
                    server_id="srv-v6-old",
                    conn_ip="2001:db8::1",
                    conn_user="ops-b",
                )
            )

        # Re-adding the same IPv6 with a new server_id and new descriptions succeeds.
        intent2 = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-v6-2",
                server_id="srv-v6-new",
                conn_ip="2001:db8::0001",
                conn_user="ops-b",
                server_name="Новое имя",
                short_desc="Новое описание после повторного осмотра",
                tags=["host", "docker"],
                tags_short_desc={"host": "Новый хост", "docker": "Новые контейнеры"},
                tags_full_desc={"host": "Полное описание нового хоста", "docker": "Docker 27"},
            )
        )
        repo.commit_server_from_intent("op-v6-2", intent2.server_id, ready_verified=True)

        # Stale delete on old ID fails with ServerNotFoundError and leaves new server intact.
        with pytest.raises(ServerNotFoundError):
            repo.delete_server("srv-v6-old")
        with pytest.raises(ServerNotFoundError):
            repo.get_server_public("srv-v6-old")

        assert repo.list_servers_public() == [
            {"server_id": "srv-v6-new", "server_name": "Новое имя", "ip": "2001:db8::1"}
        ]
        new_detail = repo.get_server_public("srv-v6-new")
        assert new_detail["server_name"] == "Новое имя"
        assert new_detail["short_desc"] == "Новое описание после повторного осмотра"
        assert new_detail["tags"] == ["host", "docker"]
    finally:
        engine.dispose()


def test_u_p1_t03_word_count_and_tag_coverage_boundaries(tmp_path: Path) -> None:
    """U-P1-T03: Exact word-count limits (4/5, 49/50, 30/31, 0), host tag, map coverage, unsupported:db."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t03.sqlite'}")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)

        def words(n: int) -> str:
            return " ".join(["слово"] * n)

        # Exact upper bounds pass.
        validate_server_fields(
            server_name=words(4),
            short_desc=words(49),
            full_desc="Полное описание",
            tags=["host"],
            tags_short_desc={"host": words(30)},
            tags_full_desc={"host": "Полное описание хоста"},
        )

        # Invalid boundary drafts must all be rejected and leave zero persisted rows.
        invalid_cases: list[dict[str, Any]] = [
            {"server_name": words(5)},
            {"server_name": "   "},
            {"short_desc": words(50)},
            {"short_desc": ""},
            {"tags": ["host"], "tags_short_desc": {"host": words(31)}, "tags_full_desc": {"host": "ok"}},
            {"tags": ["host"], "tags_short_desc": {"host": "   "}, "tags_full_desc": {"host": "ok"}},
            {"tags": ["web"], "tags_short_desc": {"web": "ok"}, "tags_full_desc": {"web": "ok"}},
            {
                "tags": ["host", "host"],
                "tags_short_desc": {"host": "ok"},
                "tags_full_desc": {"host": "ok"},
            },
            {
                "tags": ["host", "web"],
                "tags_short_desc": {"host": "ok"},  # missing web
                "tags_full_desc": {"host": "ok", "web": "ok"},
            },
            {
                "tags": ["host"],
                "tags_short_desc": {"host": "ok", "web": "extra"},  # extra key
                "tags_full_desc": {"host": "ok"},
            },
            {
                "tags": ["host", "web"],
                "tags_short_desc": {"host": "ok", "web": "ok"},
                "tags_full_desc": {"host": "ok"},  # missing web in full map
            },
        ]
        for idx, overrides in enumerate(invalid_cases):
            kwargs = _sample_intent_kwargs(
                operation_id=f"op-bad-{idx}",
                server_id=f"srv-bad-{idx}",
                conn_ip=f"192.0.2.{100 + idx}",
                tags=["host"],
                tags_short_desc={"host": "Краткое описание хоста"},
                tags_full_desc={"host": "Полное описание хоста"},
            )
            kwargs.update(overrides)
            with pytest.raises(ServerValidationError):
                repo.create_install_intent(**kwargs)

        assert repo.list_servers_public() == []

        # Valid record with host + unsupported:db saves both short and full tag descriptions.
        intent = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-unsupported-db",
                server_id="srv-db-1",
                conn_ip="192.0.2.14",
                server_name=words(4),
                short_desc=words(49),
                tags=["host", "unsupported:db"],
                tags_short_desc={
                    "host": words(30),
                    "unsupported:db": "На сервере установлена PostgreSQL.",
                },
                tags_full_desc={
                    "host": "Linux-сервер бухгалтерии, 4 vCPU, 16 GiB RAM.",
                    "unsupported:db": "PostgreSQL 16 на порту 5432, дампы в /var/backups/pg.",
                },
            )
        )
        repo.commit_server_from_intent("op-unsupported-db", intent.server_id, ready_verified=True)

        pub = repo.get_server_public("srv-db-1")
        assert pub["tags"] == ["host", "unsupported:db"]
        assert pub["tags_short_desc"]["unsupported:db"] == "На сервере установлена PostgreSQL."

        local = repo.get_local_agent_projection("srv-db-1")
        assert local.tags == ("host", "unsupported:db")
        assert local.prompt_payload()["tags-full-desc"]["unsupported:db"].startswith("PostgreSQL 16")
    finally:
        engine.dispose()


def test_card_draft_dual_key_formats_for_group_a_and_u03() -> None:
    """CardDraft accepts both Group A hyphenated and U03 snake_case keys and renders both cleanly."""
    graph_input = {
        "server-name": "Сайт кафе",
        "short-desc": "Меню и заказы кафе",
        "tags": ["host", "web"],
        "tags-short-desc": {"host": "Linux", "web": "Сайт меню"},
    }
    draft_from_graph = validate_card_draft(graph_input)
    assert draft_from_graph.to_graph_dict() == graph_input
    assert draft_from_graph.to_public_dict() == {
        "server_name": "Сайт кафе",
        "short_desc": "Меню и заказы кафе",
        "tags": ["host", "web"],
        "tags_short_desc": {"host": "Linux", "web": "Сайт меню"},
    }
    assert build_confirmation_card(graph_input) == draft_from_graph.to_public_dict()

    public_input = draft_from_graph.to_public_dict()
    draft_from_public = CardDraft.model_validate(public_input)
    assert draft_from_public.to_graph_dict() == graph_input
    assert draft_from_public.to_public_dict() == public_input

    # Reject extra/secret fields and conflicting duplicate keys.
    with pytest.raises(ServerValidationError):
        validate_card_draft({**public_input, "ssh_key": "LEAK"})
    with pytest.raises(ServerValidationError):
        validate_card_draft({**public_input, "server-name": "Другое имя"})


def test_u_p1_t04_same_name_servers_projections_and_secret_isolation(tmp_path: Path) -> None:
    """U-P1-T04: Two same-name servers, exact U01 projections, SQL ssh_key isolation, no leaks, no old chat."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p1_t04.sqlite'}")
    sql_logger = logging.getLogger("sqlalchemy.engine")
    prev_level = sql_logger.level
    capture = _SqlCaptureHandler()
    try:
        create_schema(engine)
        repo = ServerRepository(engine)
        journal = JournalStore(engine, env="client")

        key_a = "CANARY-SSH-KEY-A-82f1"
        key_b = "CANARY-SSH-KEY-B-39e4"
        form_key = "CANARY-FORM-KEY-77c8"
        user_a = "CANARY-USER-A"
        user_b = "CANARY-USER-B"
        full_a = "CANARY-FULL-DESC-A"
        full_b = "CANARY-FULL-DESC-B"
        tag_full_a = "CANARY-TAG-FULL-A"
        tag_full_b = "CANARY-TAG-FULL-B"
        old_chat_marker = "CANARY-OLD-CLOSED-CHAT-991a"

        # Closed chat in archive whose content MUST NOT appear in fresh chat model inputs.
        journal.open_session("closed-work-1", mode="work")
        journal.record_message("closed-work-1", speaker="user", text=old_chat_marker)
        journal.close_session("closed-work-1", reason="new_chat")

        # Two committed servers with identical server_name and distinct IPs/canaries.
        i_a = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-a",
                server_id="srv-cafe-a",
                conn_ip="192.0.2.10",
                conn_user=user_a,
                ssh_key=key_a,
                server_name="Сервер кафе",
                short_desc="Сайт кафе",
                full_desc=full_a,
                tags=["host", "web"],
                tags_short_desc={"host": "Хост А", "web": "Веб А"},
                tags_full_desc={"host": tag_full_a, "web": f"{tag_full_a}-web"},
            )
        )
        i_b = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-b",
                server_id="srv-cafe-b",
                conn_ip="192.0.2.11",
                conn_user=user_b,
                ssh_key=key_b,
                server_name="Сервер кафе",
                short_desc="Обмен кафе",
                full_desc=full_b,
                tags=["host", "docker"],
                tags_short_desc={"host": "Хост Б", "docker": "Докер Б"},
                tags_full_desc={"host": tag_full_b, "docker": f"{tag_full_b}-docker"},
            )
        )
        repo.commit_server_from_intent("op-a", i_a.server_id, ready_verified=True)
        repo.commit_server_from_intent("op-b", i_b.server_id, ready_verified=True)

        # Capture SQL across ALL non-transport queries.
        sql_logger.setLevel(logging.INFO)
        sql_logger.addHandler(capture)

        orch = repo.list_orchestrator_projections()
        with pytest.raises(AmbiguousServerNameError):
            repo.resolve_server_for_delegate("Сервер кафе")
        resolved_b = repo.resolve_server_for_delegate("Сервер кафе", "192.0.2.11")
        assert resolved_b.server_id == "srv-cafe-b"

        local_b = repo.get_local_agent_projection("srv-cafe-b")
        pub_list = repo.list_servers_public()
        pub_detail_b = repo.get_server_public("srv-cafe-b")

        form = validate_server_form(
            {
                "conn-ip": "192.0.2.50",
                "conn-user": "insp-user",
                "conn-ssh-key": form_key,
                "description": "Новый сервер",
            }
        )
        insp_proj = build_inspector_projection(form)
        curator_proj = repo.build_curator_projection(
            {
                "full-desc": "Новый осмотр",
                "tags": ["host"],
                "tags-full-desc": {"host": "Новые детали"},
            }
        )
        card_proj = build_confirmation_card(
            {
                "server-name": "Новый сервер",
                "short-desc": "Кратко",
                "tags": ["host"],
                "tags-short-desc": {"host": "Хост"},
            }
        )

        non_transport_sql = list(capture.statements)
        capture.statements.clear()

        # Separate transport-only query returns ssh_key ONLY for the selected server.
        creds_b = repo.get_transport_credentials("srv-cafe-b")
        transport_sql = list(capture.statements)

        # Assert SQL-level column isolation!
        non_transport_selects = [s for s in non_transport_sql if "SELECT" in s.upper()]
        transport_selects = [s for s in transport_sql if "SELECT" in s.upper()]
        assert len(non_transport_selects) >= 5
        assert all("ssh_key" not in s for s in non_transport_selects), non_transport_selects
        assert len(transport_selects) == 1
        assert "ssh_key" in transport_selects[0]

        # Transport returns exact key for B (not A), and redacts string representations.
        assert creds_b.get_ssh_key() == key_b
        assert creds_b.get_ssh_key() != key_a
        assert key_b not in repr(creds_b) and key_b not in str(creds_b)

        # Verify exact projection schemas and marker isolation.
        assert len(orch) == 2
        assert {item["ip"] for item in orch} == {"192.0.2.10", "192.0.2.11"}
        assert all(
            set(item.keys()) == {"server-name", "ip", "user", "tags", "short-desc", "tags-short-desc"}
            for item in orch
        )
        orch_json = json.dumps(orch, ensure_ascii=False)
        for forbidden in (key_a, key_b, full_a, full_b, tag_full_a, tag_full_b, old_chat_marker):
            assert forbidden not in orch_json

        local_payload = local_b.prompt_payload()
        assert set(local_payload.keys()) == {"full-desc", "tags-full-desc"}
        assert local_b.tags == ("host", "docker")
        local_json = json.dumps(local_payload, ensure_ascii=False)
        assert full_b in local_json and tag_full_b in local_json
        for forbidden in (key_a, key_b, user_a, user_b, full_a, tag_full_a, old_chat_marker):
            assert forbidden not in local_json

        # Public detail projection excludes user, ssh_key, full descriptions, and other server data.
        assert set(pub_detail_b.keys()) == {"server_name", "ip", "short_desc", "tags", "tags_short_desc"}
        pub_json = json.dumps({"list": pub_list, "detail": pub_detail_b}, ensure_ascii=False)
        for forbidden in (key_a, key_b, user_a, user_b, full_a, full_b, tag_full_a, tag_full_b):
            assert forbidden not in pub_json

        # Inspector & Curator projections match U01.
        assert insp_proj == {"conn-ip": "192.0.2.50", "conn-user": "insp-user", "description": "Новый сервер"}
        assert len(curator_proj["others"]) == 2
        assert all(set(o.keys()) == {"server-name", "tags", "short-desc"} for o in curator_proj["others"])
        curator_json = json.dumps(curator_proj, ensure_ascii=False)
        for forbidden in (key_a, key_b, form_key, user_a, user_b, full_a, full_b, tag_full_a, tag_full_b):
            assert forbidden not in curator_json

        assert set(card_proj.keys()) == {"server_name", "short_desc", "tags", "tags_short_desc"}

        # Malformed form validation error MUST NOT leak canary SSH key.
        malformed_errors: list[str] = []
        for bad_payload in (
            {"conn-ip": "192.0.2.50", "conn-user": "u", "conn-ssh-key": {"secret": form_key}, "description": "d"},
            {"conn-ip": "not-an-ip", "conn-user": "u", "conn-ssh-key": form_key, "description": "d"},
            {"conn-ip": "192.0.2.50", "conn-user": "", "conn-ssh-key": form_key, "description": "d"},
        ):
            with pytest.raises(ServerValidationError) as exc_info:
                validate_server_form(bad_payload)
            malformed_errors.append(str(exc_info.value))

        # Verify zero key leakage across SQL logs, errors, and assembled fresh-chat model inputs.
        fresh_model_inputs = {
            "orchestrator": {"servers": orch, "question": "Проверь нагрузку"},
            "local_b": {"server": local_payload, "task": "Проверь CPU"},
            "inspector": {"form": insp_proj},
            "curator": curator_proj,
        }
        all_non_transport = json.dumps(
            {
                "model_inputs": fresh_model_inputs,
                "errors": malformed_errors,
                "sql": non_transport_sql + transport_sql,
            },
            ensure_ascii=False,
        )
        for forbidden in (key_a, key_b, form_key, old_chat_marker):
            assert forbidden not in all_non_transport
    finally:
        sql_logger.removeHandler(capture)
        sql_logger.setLevel(prev_level)
        engine.dispose()


def test_u_p1_t05_not_found_vs_corruption_vs_sqlite_outage(tmp_path: Path) -> None:
    """U-P1-T05: Unknown ID, corrupted tag map, and unavailable SQLite are cleanly distinguishable."""
    db_file = tmp_path / "u_p1_t05.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    side_effects = {"ssh_calls": 0, "model_calls": 0}
    try:
        create_schema(engine)
        repo = ServerRepository(engine)

        intent = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-ok",
                server_id="srv-ok",
                conn_ip="192.0.2.40",
                tags=["host", "web"],
                tags_short_desc={"host": "Хост", "web": "Веб"},
                tags_full_desc={"host": "Полный хост", "web": "Полный веб"},
            )
        )
        repo.commit_server_from_intent("op-ok", intent.server_id, ready_verified=True)

        # 1. Unknown server_id -> ServerNotFoundError (NOT ServerReadError).
        with pytest.raises(ServerNotFoundError) as nf_exc:
            repo.get_server_public("srv-unknown")
        assert not isinstance(nf_exc.value, ServerReadError)

        # 2a. Corrupt tags_short_desc key coverage directly in SQLite -> ServerDataCorruptionError.
        with sqlite3.connect(db_file) as raw_conn:
            raw_conn.execute(
                "UPDATE servers SET tags_short_desc = ? WHERE server_id = ?",
                (json.dumps({"host": "Только хост"}), "srv-ok"),
            )
            raw_conn.commit()

        with pytest.raises(ServerDataCorruptionError) as corrupt_exc:
            repo.get_server_public("srv-ok")
        assert isinstance(corrupt_exc.value, ServerReadError)
        assert not isinstance(corrupt_exc.value, StorageUnavailableError)
        assert "Только хост" not in str(corrupt_exc.value)

        with pytest.raises(ServerDataCorruptionError):
            repo.list_orchestrator_projections()

        # 2b. Corrupt raw JSON syntax directly in SQLite -> still ServerDataCorruptionError.
        with sqlite3.connect(db_file) as raw_conn:
            raw_conn.execute(
                "UPDATE servers SET tags_short_desc = ? WHERE server_id = ?",
                ("{corrupted-json", "srv-ok"),
            )
            raw_conn.commit()

        with pytest.raises(ServerDataCorruptionError):
            repo.get_server_public("srv-ok")

        # 3. Drop table / disable SQLite -> StorageUnavailableError (distinct from corruption & not found).
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE servers"))

        with pytest.raises(StorageUnavailableError) as unavail_exc:
            repo.get_server_public("srv-ok")
        assert isinstance(unavail_exc.value, ServerReadError)
        assert not isinstance(unavail_exc.value, ServerDataCorruptionError)

        with pytest.raises(StorageUnavailableError):
            repo.list_servers_public()
    finally:
        engine.dispose()

    # Also verify physically unreadable/corrupted SQLite file yields StorageUnavailableError.
    bad_db = tmp_path / "corrupt_file.sqlite"
    bad_db.write_bytes(b"THIS IS NOT A SQLITE FILE")
    bad_engine = create_sqlite_engine(f"sqlite:///{bad_db}")
    try:
        bad_repo = ServerRepository(bad_engine)
        with pytest.raises(StorageUnavailableError):
            bad_repo.list_servers_public()
        with pytest.raises(StorageUnavailableError):
            bad_repo.get_server_public("srv-ok")
    finally:
        bad_engine.dispose()

    assert side_effects == {"ssh_calls": 0, "model_calls": 0}


def test_secret_str_input_on_intent_and_transport_credentials(tmp_path: Path) -> None:
    """Verify SecretStr works cleanly through intent -> commit -> transport credentials."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'secret_str.sqlite'}")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)
        intent = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-sec",
                server_id="srv-sec",
                ssh_key=SecretStr("SYNTHETIC-SECRETSTR-KEY"),  # type: ignore[arg-type]
            )
        )
        intent_creds = repo.get_intent_transport_credentials("op-sec")
        assert intent_creds.get_ssh_key() == "SYNTHETIC-SECRETSTR-KEY"
        assert "SYNTHETIC-SECRETSTR-KEY" not in repr(intent_creds)

        repo.commit_server_from_intent("op-sec", intent.server_id, ready_verified=True)
        srv_creds = repo.get_transport_credentials("srv-sec")
        assert srv_creds.get_ssh_key() == "SYNTHETIC-SECRETSTR-KEY"
        assert "SYNTHETIC-SECRETSTR-KEY" not in repr(srv_creds)
    finally:
        engine.dispose()


def test_server_id_validation_deferred_raiseload_and_commit_time_dup_ip(tmp_path: Path) -> None:
    """Verify server_id rules, deferred_raiseload on ssh_key, commit-time duplicate IP, and no partial list."""
    from sqlalchemy.exc import InvalidRequestError

    from stackhand.app.servers import ServerRow, validate_server_id

    for bad_id in ("", "   ", ".", "..", "a/b", "/srv", "srv\x001"):
        with pytest.raises(ServerValidationError):
            validate_server_id(bad_id)

    db_file = tmp_path / "extra_u01.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_file}")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)

        # Two intents for same canonical IPv6 under different users before commit -> 2nd commit must fail!
        i1 = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-race-1",
                server_id="srv-race-1",
                conn_ip="2001:db8::99",
                conn_user="u1",
            )
        )
        i2 = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-race-2",
                server_id="srv-race-2",
                conn_ip="2001:0db8:0:0:0:0:0:99",
                conn_user="u2",
            )
        )
        repo.commit_server_from_intent("op-race-1", i1.server_id, ready_verified=True)
        with pytest.raises(DuplicateServerIPError):
            repo.commit_server_from_intent("op-race-2", i2.server_id, ready_verified=True)

        # Even if raw ORM ServerRow is loaded, accessing ssh_key triggers deferred_raiseload.
        with Session(engine) as sess:
            raw_row = sess.get(ServerRow, "srv-race-1")
            assert raw_row is not None
            with pytest.raises(InvalidRequestError):
                _ = raw_row.ssh_key

        # Second valid server committed, then corrupt ONE row's server_name -> list_servers_public gives NO partial list.
        i3 = repo.create_install_intent(
            **_sample_intent_kwargs(
                operation_id="op-ok-2",
                server_id="srv-ok-2",
                conn_ip="192.0.2.88",
            )
        )
        repo.commit_server_from_intent("op-ok-2", i3.server_id, ready_verified=True)
        with sqlite3.connect(db_file) as raw_conn:
            raw_conn.execute(
                "UPDATE servers SET server_name = ? WHERE server_id = ?",
                ("один два три четыре пять", "srv-ok-2"),
            )
            raw_conn.commit()
        with pytest.raises(ServerDataCorruptionError):
            repo.list_servers_public()
    finally:
        engine.dispose()


def test_u01_sql_column_isolation_across_all_projections_and_transport() -> None:
    """Verify strict SQL column isolation (ssh_key fetched ONLY in transport query) across same-name servers."""
    engine = create_sqlite_engine("sqlite://")
    try:
        create_schema(engine)
        repo = ServerRepository(engine)

        canary_key_a = "SYNTHETIC-COL-ISOLATION-KEY-A-91f0"
        canary_key_b = "SYNTHETIC-COL-ISOLATION-KEY-B-44c2"
        canary_form_key = "SYNTHETIC-COL-ISOLATION-FORM-KEY-88d7"

        intent_a = repo.create_install_intent(
            operation_id="op-iso-a",
            session_id="add-iso-a",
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
                "web": "Nginx 1.24, TLS-сертификат для cafe.example.",
            },
            inspected_on=date(2026, 12, 7),
        )
        intent_b = repo.create_install_intent(
            operation_id="op-iso-b",
            session_id="add-iso-b",
            card_revision=2,
            manifest_version="toolkit-1.0.0",
            conn_ip="2001:0db8:0000:0000:0000:0000:0000:0012",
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
                "host": "Debian 12, 8 vCPU, 16 GiB RAM.",
                "docker": "Docker Engine 27, контейнеры sync-worker и queue-bridge.",
                "unsupported:db": "PostgreSQL 16 на порту 5432.",
            },
            inspected_on=date(2026, 12, 7),
        )

        repo.commit_server_from_intent("op-iso-a", intent_a.server_id, ready_verified=True)
        receipt_b = repo.commit_server_from_intent("op-iso-b", intent_b.server_id, ready_verified=True)
        assert receipt_b.ip == "2001:db8::12"

        sql_logger = logging.getLogger("sqlalchemy.engine")
        prev_level = sql_logger.level
        capture = _SqlCaptureHandler()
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

            creds_b = repo.get_transport_credentials(target_b.server_id)
            transport_sql = list(capture.statements)
        finally:
            sql_logger.removeHandler(capture)
            sql_logger.setLevel(prev_level)

        non_transport_selects = [s for s in non_transport_sql if "SELECT" in s.upper()]
        transport_selects = [s for s in transport_sql if "SELECT" in s.upper()]
        assert non_transport_selects
        assert all("ssh_key" not in stmt for stmt in non_transport_selects)
        assert any("ssh_key" in stmt for stmt in transport_selects)
        assert creds_b.get_ssh_key() == canary_key_b
        assert canary_key_b not in repr(creds_b)
        assert len(orch) == 2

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
                "creds_repr": repr(creds_b),
                "sql": non_transport_sql + transport_sql,
            },
            ensure_ascii=False,
        )
        for canary in (canary_key_a, canary_key_b, canary_form_key):
            assert canary not in inspected_surfaces
    finally:
        engine.dispose()

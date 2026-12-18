"""Phase A-05 tests for Check Rows 13 (Landmark), 14 (3rd card), 15 (decline/Stop), and 16 (strict msgpack, 400 ceiling, Window inlining)."""

from __future__ import annotations

import asyncio
import copy
import subprocess
import sys
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pydantic import SecretStr

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    CURATOR_AFTER_THIRD_CARD_NOTE,
    AddConsentPayload,
    AddGraphDeps,
    ConsentHandoffResult,
    SessionBudgetRegistry,
    add_state_from_dict,
    build_add_graph,
    compile_add_graph,
    consent_payload_from_dict,
    parse_reply_message,
)
from stackhand.agents.dispatch import _resolve_model_for_validation
from stackhand.app.graph_adapter import LangGraphSessionRunner, SessionRuntimeContext
from stackhand.app.schemas import CardEventData, ConfirmInput, SessionInputRequest
from stackhand.app.servers import TransportCredentials
from stackhand.app.sessions import SessionConflictError, SessionManager
from stackhand.handles import HANDLES_BY_NAME, available
from stackhand.inference import (
    SessionCallBudget,
    TurnRunner,
    make_scripted_tool_reply,
)

from .helpers_a05 import (
    admit_and_start_add_session,
    assert_no_secret_leak,
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_sqlite_env,
    read_dispatch_validations,
    seed_server_for_fixture_host,
    send_add_confirm,
    send_add_decline,
    send_add_remark,
    send_add_reply,
    send_add_stop,
    step_utc_clock,
)
from .helpers_a06 import resolve_session_install_operation_id


def _make_recording_receiver(
    bucket: list[AddConsentPayload],
    result: ConsentHandoffResult | None = None,
) -> Any:
    def _receiver(
        payload: AddConsentPayload,
        runtime: SessionRuntimeContext | None,
    ) -> ConsentHandoffResult | None:
        _ = runtime
        bucket.append(payload)
        return result

    return _receiver


async def test_row13_landmark_end_to_end_three_revisions_reconnect_and_consent_handoff(
    tmp_path: Path,
) -> None:
    """Row 13 (Landmark / Ориентир): `/backup`->`/mnt/nas/pg` + `insp.path_check` + `unsupported:db` + cafe QA + 3 card revisions + reconnect + `confirm` -> exact 3rd revision in `ConsentReceiver` without install, SQLite write, or `added`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row13_landmark.sqlite")
    async with FixtureHost() as host:
        try:
            # Configure real host: PostgreSQL 15 + cron backup to /mnt/nas/pg (NO /backup!) + host install rights
            configure_inspection_host(
                host,
                packages=(("openssh-server", "8.9p1"), ("postgresql-15", "15.8")),
                services_lines=(
                    "ssh.service loaded active running OpenBSD Secure Shell server",
                    "postgresql.service loaded active running PostgreSQL RDBMS",
                ),
                cron_backup_line="0 2 * * * root /usr/bin/pg_dump -Fc cafe_db -f /mnt/nas/pg/cafe_db.dump",
                backup_files={"/mnt/nas/pg/cafe_db.dump": b"PGDMP-CAFE-18"},
                allowed_profiles=("host",),
            )
            # Existing neighbor cafe at Tverskaya 12
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-cafe-12",
                session_id="sess-cafe-12",
                server_id="srv-cafe-12",
                server_name="Кафе Тверская 12",
                ip="192.0.2.12",
                short_desc="Кассовый сервер кафе на Тверской, 12",
                full_desc="Полное описание соседа NEIGHBOR-FULL-CANARY",
                tags=("host",),
                tags_short_desc={"host": "Linux, касса дома 12."},
                tags_full_desc={"host": "NEIGHBOR-TAG-FULL-CANARY"},
            )
            initial_servers = repo.list_servers_public()
            assert len(initial_servers) == 1

            received_consents: list[AddConsentPayload] = []
            consent_entered = asyncio.Event()
            consent_release = asyncio.Event()

            async def _test_consent_receiver(
                payload: AddConsentPayload,
                runtime: SessionRuntimeContext | None,
            ) -> ConsentHandoffResult:
                _ = runtime
                received_consents.append(payload)
                consent_entered.set()
                await consent_release.wait()
                # A-05 test receiver: NEVER installs, NEVER writes SQLite, NEVER returns `added`!
                return ConsentHandoffResult(
                    close_reason="stopped",
                    final_message=(
                        "Согласие на редакцию зафиксировано тестовым приёмником; "
                        "установка и запись сервера выполняются в A-06."
                    ),
                    step_name="a05_test_consent_receiver",
                )

            client = make_a05_client(
                [
                    # --- Inspector cycle ---
                    make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/backup"},
                        call_id="lm-p1",
                        thinking="INSP-TH-1 проверяю /backup",
                    ),
                    make_scripted_tool_reply(
                        "insp.backup_jobs",
                        {},
                        call_id="lm-bj",
                        thinking="INSP-TH-2 проверяю задания бэкапа",
                    ),
                    make_scripted_tool_reply(
                        "insp.os_packages",
                        {},
                        call_id="lm-pkg",
                        thinking="INSP-TH-3 проверяю пакеты и СУБД",
                    ),
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "Вы указали `/backup`, но такого каталога на сервере нет. "
                                "В задании указан `/mnt/nas/pg`. Это нужное хранилище копий?"
                            )
                        },
                        call_id="lm-ask",
                        thinking="INSP-TH-4 уточняю расхождение путей",
                    ),
                    make_scripted_tool_reply(
                        "insp.path_check",
                        {"path": "/mnt/nas/pg"},
                        call_id="lm-p2",
                        thinking="INSP-TH-5 проверяю подтверждённый путь /mnt/nas/pg",
                    ),
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": (
                                "Кассовый сервер кафе на Тверской с PostgreSQL 15. "
                                "Задание резервного копирования указывает /mnt/nas/pg "
                                "(каталог проверен, назначение подтвердил инженер)."
                            ),
                            "tags": ["host", "unsupported:db"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, 2 vCPU, 8 ГБ RAM; бэкапы по cron в /mnt/nas/pg.",
                                "unsupported:db": "Обнаружена PostgreSQL 15 (внутренняя диагностика БД вне минимума).",
                            },
                        },
                        call_id="lm-sub",
                        thinking="INSP-TH-6 передаю артефакт куратору",
                    ),
                    # --- Curator cycle ---
                    # 1. QA to distinguish from Кафе Тверская 12
                    make_scripted_tool_reply(
                        "QA",
                        {
                            "question": (
                                "Уже есть кассовый сервер кафе на Тверской, 12. "
                                "В каком доме находится кафе, которое вы добавляете?"
                            )
                        },
                        call_id="lm-qa",
                        thinking="CUR-TH-1 уточняю адрес кафе",
                    ),
                    # 2. Card Revision 1
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Кафе Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, бэкапы в /mnt/nas/pg.",
                                "unsupported:db": "Установлена PostgreSQL 15 (без логгеров СУБД).",
                            },
                        },
                        call_id="lm-c1",
                        thinking="CUR-TH-2 первая редакция карточки",
                    ),
                    # 3. Card Revision 2 (after name edit remark)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Касса Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, бэкапы в /mnt/nas/pg.",
                                "unsupported:db": "Установлена PostgreSQL 15 (без логгеров СУБД).",
                            },
                        },
                        call_id="lm-c2",
                        thinking="CUR-TH-3 вторая редакция с новым именем",
                    ),
                    # 4. Card Revision 3 (preserves name edit AND applies short-desc edit!)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Касса Тверская 18",
                            "short-desc": "Основной кассовый сервер кафе на Тверской, 18 с PostgreSQL",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04, бэкапы в /mnt/nas/pg.",
                                "unsupported:db": "Установлена PostgreSQL 15 (без логгеров СУБД).",
                            },
                        },
                        call_id="lm-c3",
                        thinking="CUR-TH-4 третья редакция с обеими правками",
                    ),
                ],
                fixture_ref="row13-landmark",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            prepared_wait_log: list[str] = []
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_test_consent_receiver,
                on_prepare_wait=lambda w: prepared_wait_log.append(w.wait_id),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            # Step 1: Admitted form -> inspector asks about /backup vs /mnt/nas/pg
            sid, raw_key = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.70",
                description="Кассовый сервер кафе на Тверской, резервные копии лежат в /backup",
                operation_id="op-landmark-13",
            )
            await send_add_reply(mgr, sid, "Да, это наш NAS /mnt/nas/pg", cmd_id="cmd-lm-r1")

            # Step 2: Curator asks house number -> engineer answers house 18 -> Card 1!
            snap_qa = await mgr.get_snapshot(sid)
            assert snap_qa.pending is not None and snap_qa.pending.kind == "question"
            await send_add_reply(mgr, sid, "У нового кафе дом 18", cmd_id="cmd-lm-r2")

            snap_c1 = await mgr.get_snapshot(sid)
            assert snap_c1.pending is not None and snap_c1.pending.kind == "card"
            w1 = snap_c1.pending.id

            # Step 3: Remark 1 (edit name) -> Card 2 with new wait_id & updated name
            await send_add_remark(
                mgr, sid, "Назовите сервер «Касса Тверская 18»", cmd_id="cmd-lm-rem1"
            )
            snap_c2 = await mgr.get_snapshot(sid)
            assert snap_c2.pending is not None and snap_c2.pending.kind == "card"
            w2 = snap_c2.pending.id
            assert w2 != w1
            c2_ev = [ev.data for ev in snap_c2.events if ev.data.kind == "card"][-1]
            assert c2_ev.revision == 2
            assert c2_ev.server_name == "Касса Тверская 18"

            # Step 4: Remark 2 (edit short-desc) -> Card 3 with new wait_id & BOTH edits preserved!
            await send_add_remark(
                mgr,
                sid,
                "Укажите в описании, что это основной кассовый сервер с PostgreSQL",
                cmd_id="cmd-lm-rem2",
            )
            snap_c3 = await mgr.get_snapshot(sid)
            assert snap_c3.pending is not None and snap_c3.pending.kind == "card"
            w3 = snap_c3.pending.id
            assert len({w1, w2, w3}) == 3  # Distinct wait_id for each revision!
            c3_ev = [ev.data for ev in snap_c3.events if ev.data.kind == "card"][-1]
            assert c3_ev.revision == 3
            assert c3_ev.server_name == "Касса Тверская 18"
            assert c3_ev.short_desc == "Основной кассовый сервер кафе на Тверской, 18 с PostgreSQL"
            assert c3_ev.tags == ["host", "unsupported:db"]
            assert "host" in c3_ev.consent_text
            assert "без установки дополнительных сборщиков" in c3_ev.consent_text

            # Step 5: Simulate SSE disconnect & reconnect -> wait_id MUST stay identical, 0 new model calls!
            backlog, queue = await mgr.subscribe_events(sid, after_cursor=0)
            assert len(backlog) >= 3
            assert queue is not None
            await mgr.unsubscribe_events(sid, queue)
            snap_reconnect = await mgr.get_snapshot(sid)
            assert snap_reconnect.pending is not None
            assert snap_reconnect.pending.id == w3
            assert snap_reconnect.cursor == snap_c3.cursor
            model_calls_before_confirm = len(client.snapshots)
            assert model_calls_before_confirm == 10
            prepare_count_before_confirm = len(prepared_wait_log)

            # Step 6: Confirm 3rd revision -> enters protected install & hands off to ConsentReceiver WITHOUT model calls!
            confirmed_wid = await send_add_confirm(
                mgr, sid, cmd_id="cmd-lm-confirm", wait_background=False
            )
            assert confirmed_wid == w3
            await asyncio.wait_for(consent_entered.wait(), timeout=5.0)

            # Inspect LIVE protected snapshot while paused inside test ConsentReceiver:
            snap_live = await mgr.get_snapshot(sid)
            assert snap_live.mode == "add"
            assert snap_live.pending is None
            assert snap_live.can_stop is False
            assert snap_live.closed is None
            assert snap_live.current_status is not None
            assert snap_live.current_status.can_stop is False

            # Verify exact AddConsentPayload delivered to A-05 test receiver!
            assert len(received_consents) == 1
            payload = received_consents[0]
            install_op_id = resolve_session_install_operation_id(
                journal,
                sid,
                admission_op_id="op-landmark-13",
                fallback_install_op_id=payload.operation_id,
            )
            assert payload.session_id == sid
            assert payload.operation_id == install_op_id
            if payload.preflight_operation_id is not None:
                assert payload.preflight_operation_id == "op-landmark-13"
                assert payload.operation_id != "op-landmark-13"
            assert payload.command_id == "cmd-lm-confirm"
            assert payload.wait_id == w3
            assert payload.revision == 3
            assert payload.card.server_name == "Касса Тверская 18"
            assert (
                payload.card.short_desc
                == "Основной кассовый сервер кафе на Тверской, 18 с PostgreSQL"
            )
            assert payload.card.tags == ("host", "unsupported:db")
            assert payload.artifact.tags == ("host", "unsupported:db")
            assert "/mnt/nas/pg" in payload.artifact.full_desc
            assert payload.supported_manifest_tags == ("host",)
            assert payload.form.conn_ip == "192.0.2.70"

            # Release test receiver barrier and await clean completion
            consent_release.set()
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            # Verify ZERO additional model calls after confirm, ZERO re-run of prepare_wait!
            assert len(client.snapshots) == model_calls_before_confirm
            assert len(prepared_wait_log) == prepare_count_before_confirm

            # Verify NO `added`, NO host installation writes, NO new SQLite server rows!
            snap_final = await mgr.get_snapshot(sid)
            assert snap_final.closed is not None
            assert snap_final.closed.reason != "added"
            assert len(host.write_operations) == 0
            assert repo.list_servers_public() == initial_servers

            # Verify strict curator isolation (zero inspector raw observations / thinking / SSH creds / neighbor full desc)!
            for snap_cur in client.snapshots[6:]:
                body_txt = snap_cur.prepared.body.decode("utf-8")
                for forbidden in (
                    "INSP-TH-",
                    "NEIGHBOR-FULL-CANARY",
                    "NEIGHBOR-TAG-FULL-CANARY",
                    "192.0.2.70",
                    "PGDMP-CAFE-18",
                ):
                    assert forbidden not in body_txt

            # Verify ZERO SSH key leakage across snapshots, journal, AND LangGraph checkpoints!
            key_lines = [line.strip() for line in raw_key.splitlines() if len(line.strip()) >= 12]
            assert_no_secret_leak(
                [raw_key, *key_lines[:2]],
                snapshots=client.snapshots,
                journal=journal,
                session_id=sid,
                checkpointer=runner.checkpointer,
            )

            # Verify checkpointed consent_handoff round-trips losslessly!
            cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
            assert cp is not None
            rt = consent_payload_from_dict(cp.checkpoint["channel_values"]["consent_handoff"])
            assert rt == payload
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row14_third_card_remark_rename_gives_last_card_without_fourth_show(
    tmp_path: Path,
) -> None:
    """Row 14a: On 3rd shown card `remark` (rename) -> `tools` only `confirmation`+`deny`, SystemMessage note present, valid `confirmation` closes with `last_card` BEFORE 4th show."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row14a_last_card.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            consents: list[AddConsentPayload] = []

            client = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Кассовый сервер кафе на Тверской, 18.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Linux, касса."},
                        },
                        call_id="r14a-sub",
                    ),
                    # Card 1
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Кафе Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r14a-c1",
                    ),
                    # Card 2
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Касса Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r14a-c2",
                    ),
                    # Card 3
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Касса Тверская 18",
                            "short-desc": "Основной кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r14a-c3",
                    ),
                    # After 3rd card remark (rename) -> valid confirmation -> triggers `last_card` BEFORE 4th show!
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Тверская 18 касса",
                            "short-desc": "Основной кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r14a-c4-last",
                    ),
                ],
                fixture_ref="row14a-last-card",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 10, 20, 0, tzinfo=UTC))
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_make_recording_receiver(consents),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.71",
                description="Кассовый сервер кафе на Тверской, 18",
                operation_id="op-row14a",
            )
            await send_add_remark(mgr, sid, "Назовите сервер «Касса Тверская 18»", cmd_id="cmd-r14a-1")
            await send_add_remark(mgr, sid, "Добавьте слово Основной", cmd_id="cmd-r14a-2")
            # Remark on 3rd shown card!
            await send_add_remark(mgr, sid, "Переименуйте в «Тверская 18 касса»", cmd_id="cmd-r14a-3")
            client.assert_complete()

            # Verify curator's turn after 3rd card remark had ONLY `confirmation` & `deny` + exact SystemMessage line!
            after3_snap = client.snapshots[4]
            assert [t["function"]["name"] for t in after3_snap.tools] == ["confirmation", "deny"]
            assert CURATOR_AFTER_THIRD_CARD_NOTE in str(after3_snap.messages[0].content)

            # Verify session closed with `last_card`, ONLY 3 cards ever shown (NO 4th card!), 0 consents, 0 SQLite rows!
            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "last_card"
            card_events = [ev.data for ev in snap.events if isinstance(ev.data, CardEventData)]
            assert [ev.revision for ev in card_events] == [1, 2, 3]
            assert len(consents) == 0
            assert len(repo.list_servers_public()) == 0
            assert len(host.write_operations) == 0

            cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
            assert cp is not None
            add_st = add_state_from_dict(cp.checkpoint["channel_values"]["add_state"])
            assert add_st.curator_quotas.shown_cards == 3
            assert add_st.curator_quotas.confirmation_remaining == 0
        finally:
            await mgr.shutdown()
            engine.dispose()


@pytest.mark.parametrize(
    ("remark_text", "deny_reason", "suffix"),
    [
        (
            "Уберите тег Docker",
            "В этой карточке можно поправить название и общее описание. Изменить тег здесь нельзя. Добавление отменено.",
            "tag",
        ),
        (
            "Передумал, не добавляйте сервер",
            "Добавление сервера отменено по вашему запросу.",
            "cancel",
        ),
    ],
)
async def test_row14_third_card_remark_change_tag_or_cancel_gives_deny(
    tmp_path: Path,
    remark_text: str,
    deny_reason: str,
    suffix: str,
) -> None:
    """Row 14b: On 3rd shown card `remark` requesting tag change or cancellation -> curator emits `deny(reason)`."""
    engine, repo, journal = make_sqlite_env(tmp_path, f"row14b_deny_{suffix}.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host", "docker"))
            consents: list[AddConsentPayload] = []

            client = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер с Docker.",
                            "tags": ["host", "docker"],
                            "tags-full-desc": {"host": "Ubuntu 22.04.", "docker": "Контейнер api."},
                        },
                        call_id=f"r14b-{suffix}-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Докер 1",
                            "short-desc": "Сервер контейнеров",
                            "tags-short-desc": {"host": "Ubuntu 22.04.", "docker": "Контейнер api."},
                        },
                        call_id=f"r14b-{suffix}-c1",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Докер 2",
                            "short-desc": "Сервер контейнеров",
                            "tags-short-desc": {"host": "Ubuntu 22.04.", "docker": "Контейнер api."},
                        },
                        call_id=f"r14b-{suffix}-c2",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Докер 3",
                            "short-desc": "Сервер контейнеров API",
                            "tags-short-desc": {"host": "Ubuntu 22.04.", "docker": "Контейнер api."},
                        },
                        call_id=f"r14b-{suffix}-c3",
                    ),
                    # On 3rd card remark -> curator chooses deny(reason)!
                    make_scripted_tool_reply(
                        "deny",
                        {"reason": deny_reason},
                        call_id=f"r14b-{suffix}-deny",
                    ),
                ],
                fixture_ref=f"row14b-deny-{suffix}",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 10, 30, 0, tzinfo=UTC))
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_make_recording_receiver(consents),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps)),
            )

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.72",
                description="Сервер контейнеров",
                operation_id=f"op-row14b-{suffix}",
                create_cmd=f"cmd-open-r14b-{suffix}",
                applicable_profiles=("host", "docker"),
            )
            await send_add_remark(mgr, sid, "Имя Докер 2", cmd_id=f"cmd-r14b-{suffix}-1")
            await send_add_remark(mgr, sid, "Имя Докер 3", cmd_id=f"cmd-r14b-{suffix}-2")
            await send_add_remark(mgr, sid, remark_text, cmd_id=f"cmd-r14b-{suffix}-3")
            client.assert_complete()

            assert [t["function"]["name"] for t in client.snapshots[4].tools] == ["confirmation", "deny"]
            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "deny"
            assert any(
                ev.data.kind == "message" and ev.data.text == deny_reason
                for ev in snap.events
            )
            assert len(consents) == 0
            assert len(repo.list_servers_public()) == 0
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row15_decline_and_stop_before_consent_via_session_manager_and_direct_graph(
    tmp_path: Path,
) -> None:
    """Row 15: `decline` -> `deny` and `Stop` before consent -> `stopped`, 0 extra model calls & 0 `ConsentReceiver` calls."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row15_decline_stop.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            clock = step_utc_clock(datetime(2026, 12, 8, 10, 40, 0, tzinfo=UTC))

            # --- 15a. Decline button on card via SessionManager ---
            consents_a: list[AddConsentPayload] = []
            client_a = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Linux-сервер.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r15a-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Узел А",
                            "short-desc": "Тестовый Linux-сервер",
                            "tags-short-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r15a-card",
                    ),
                ],
                fixture_ref="row15a-decline",
            )
            deps_a = AddGraphDeps(
                turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_make_recording_receiver(consents_a),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_a = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps_a)),
            )
            try:
                sid_a, _ = await admit_and_start_add_session(
                    mgr_a,
                    host,
                    conn_ip="192.0.2.73",
                    description="Узел А",
                    operation_id="op-row15a",
                    create_cmd="cmd-open-r15a",
                )
                assert len(client_a.snapshots) == 2
                await send_add_decline(mgr_a, sid_a, cmd_id="cmd-r15a-decline")
                client_a.assert_complete()

                snap_a = await mgr_a.get_snapshot(sid_a)
                assert snap_a.closed is not None
                assert snap_a.closed.reason == "deny"
                assert len(client_a.snapshots) == 2  # ZERO extra model calls!
                assert len(consents_a) == 0  # ZERO calls to ConsentReceiver!
            finally:
                await mgr_a.shutdown()

            # --- 15b. Stop before consent (on open card AND during inspector question) via SessionManager ---
            consents_b: list[AddConsentPayload] = []
            client_b = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Linux-сервер Б.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r15b-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Узел Б",
                            "short-desc": "Тестовый Linux-сервер Б",
                            "tags-short-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r15b-card",
                    ),
                ],
                fixture_ref="row15b-stop-card",
            )
            deps_b = AddGraphDeps(
                turn_runner=TurnRunner(client_b, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_make_recording_receiver(consents_b),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_b = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps_b)),
            )
            try:
                sid_b, _ = await admit_and_start_add_session(
                    mgr_b,
                    host,
                    conn_ip="192.0.2.74",
                    description="Узел Б",
                    operation_id="op-row15b",
                    create_cmd="cmd-open-r15b",
                )
                snap_open = await mgr_b.get_snapshot(sid_b)
                assert snap_open.pending is not None and snap_open.pending.kind == "card"
                stale_wait_id = snap_open.pending.id

                await send_add_stop(mgr_b, sid_b, cmd_id="cmd-r15b-stop")
                client_b.assert_complete()

                snap_b = await mgr_b.get_snapshot(sid_b)
                assert snap_b.closed is not None
                assert snap_b.closed.reason == "stopped"
                assert len(client_b.snapshots) == 2  # ZERO extra model calls!
                assert len(consents_b) == 0

                # Late confirm after Stop MUST be rejected with 409 and never call ConsentReceiver!
                with pytest.raises(SessionConflictError):
                    await mgr_b.submit_input(
                        sid_b,
                        SessionInputRequest(
                            command_id="cmd-r15b-late-confirm",
                            input=ConfirmInput(kind="confirm", wait_id=stale_wait_id),
                        ),
                    )
                assert len(consents_b) == 0
            finally:
                await mgr_b.shutdown()

            # --- 15c. Direct compile_add_graph decline & stop handling (without SessionManager) ---
            consents_c: list[AddConsentPayload] = []
            client_c = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Linux-сервер В.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r15c-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Узел В",
                            "short-desc": "Тестовый Linux-сервер В",
                            "tags-short-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r15c-card",
                    ),
                ],
                fixture_ref="row15c-direct-decline",
            )
            creds_c = TransportCredentials(
                ip="192.0.2.75",
                user=host.allowed_user,
                _ssh_key=SecretStr(host.user_key.export_private_key().decode("utf-8")),
                operation_id="op-row15c",
            )
            deps_c = AddGraphDeps(
                turn_runner=TurnRunner(client_c, get_real_qwen38_gate(), utc_now=clock),
                transport_credentials=creds_c,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_make_recording_receiver(consents_c),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            app_c = compile_add_graph(deps_c)
            cfg_c = {"configurable": {"thread_id": "sess-r15c"}}
            out_card = await app_c.ainvoke(
                {
                    "session_id": "sess-r15c",
                    "operation_id": "op-row15c",
                    "form_ip": "192.0.2.75",
                    "form_user": host.allowed_user,
                    "form_description": "Узел В",
                },
                config=cfg_c,
            )
            wid_c = out_card["__interrupt__"][0].value["wait_id"]
            out_decl = await app_c.ainvoke(
                Command(resume={"type": "decline", "wait_id": wid_c}),
                config=cfg_c,
            )
            client_c.assert_complete()
            assert out_decl["close_reason"] == "deny"
            assert len(consents_c) == 0
            assert len(host.write_operations) == 0
            assert len(repo.list_servers_public()) == 0
        finally:
            engine.dispose()


async def test_row16_strict_msgpack_checkpoint_hygiene_and_shared_400_call_ceiling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Row 16a & 16b: `AddLangGraphState` passes `LANGGRAPH_STRICT_MSGPACK=true` with 0 warnings; 400-call ceiling spans inspector + curator."""
    monkeypatch.setenv("LANGGRAPH_STRICT_MSGPACK", "true")
    engine, _repo, journal = make_sqlite_env(tmp_path, "row16_msgpack_400.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            clock = step_utc_clock(datetime(2026, 12, 8, 11, 0, 0, tzinfo=UTC))

            # --- Part A: Strict msgpack across full add flow -> 0 unregistered-type warnings! ---
            consents: list[AddConsentPayload] = []
            client_mp = make_a05_client(
                [
                    make_scripted_tool_reply("insp.hardware", {}, call_id="mp-hw"),
                    make_scripted_tool_reply("ask-user", {"question": "Подтвердите роль?"}, call_id="mp-ask"),
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер msgpack.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="mp-sub",
                    ),
                    make_scripted_tool_reply("QA", {"question": "Какая площадка?"}, call_id="mp-qa"),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер Площадка 1",
                            "short-desc": "Сервер на площадке 1",
                            "tags-short-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="mp-card",
                    ),
                ],
                fixture_ref="row16-msgpack",
            )
            creds_mp = TransportCredentials(
                ip="192.0.2.76",
                user=host.allowed_user,
                _ssh_key=SecretStr(host.user_key.export_private_key().decode("utf-8")),
                operation_id="op-mp-16",
            )
            deps_mp = AddGraphDeps(
                turn_runner=TurnRunner(client_mp, get_real_qwen38_gate(), utc_now=clock),
                transport_credentials=creds_mp,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                consent_receiver=_make_recording_receiver(
                    consents,
                    ConsentHandoffResult(close_reason=None),
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            cp = InMemorySaver()
            app_mp = compile_add_graph(deps_mp, checkpointer=cp)
            cfg_mp = {"configurable": {"thread_id": "sess-mp-16"}}

            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                o1 = await app_mp.ainvoke(
                    {
                        "session_id": "sess-mp-16",
                        "operation_id": "op-mp-16",
                        "form_ip": "192.0.2.76",
                        "form_user": host.allowed_user,
                        "form_description": "Сервер msgpack",
                    },
                    config=cfg_mp,
                )
                o2 = await app_mp.ainvoke(
                    Command(resume={"type": "reply", "wait_id": o1["__interrupt__"][0].value["wait_id"], "text": "Да"}),
                    config=cfg_mp,
                )
                o3 = await app_mp.ainvoke(
                    Command(resume={"type": "reply", "wait_id": o2["__interrupt__"][0].value["wait_id"], "text": "Площадка 1"}),
                    config=cfg_mp,
                )
                o4 = await app_mp.ainvoke(
                    Command(resume={"type": "confirm", "wait_id": o3["__interrupt__"][0].value["wait_id"], "command_id": "cmd-mp-c"}),
                    config=cfg_mp,
                )

            msgpack_warnings = [
                w for w in caught if "msgpack" in str(w.message).lower() or "unregistered" in str(w.message).lower()
            ]
            assert msgpack_warnings == []
            client_mp.assert_complete()
            # Direct standalone compile_add_graph preserves close_reason=None (NEVER fabricates `added`!)
            assert o4["close_reason"] is None
            assert len(consents) == 1
            assert consents[0].revision == 1

            # --- Part B: Shared 400-call ceiling across inspector (#399) + curator (#400) ---
            budget_reg = SessionBudgetRegistry()
            budget_reg.register("sess-cap-400", SessionCallBudget.for_mode("add", used=398))
            client_400 = make_a05_client(
                [
                    # Call #399 (Inspector): submit -> hands off to curator
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер на границе 400 вызовов.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="c400-sub",
                    ),
                    # Call #400 (Curator): valid confirmation on 400th send -> format evaluated, NOT executed, closes model_limit!
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер 400",
                            "short-desc": "Сервер на 400-й отправке",
                            "tags-short-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="c400-card",
                    ),
                ],
                fixture_ref="row16-cap-400",
            )
            creds_400 = TransportCredentials(
                ip="192.0.2.77",
                user=host.allowed_user,
                _ssh_key=SecretStr(host.user_key.export_private_key().decode("utf-8")),
                operation_id="op-cap-400",
            )
            journal.open_session("sess-cap-400", mode="add", operation_id="op-cap-400")
            deps_400 = AddGraphDeps(
                turn_runner=TurnRunner(client_400, get_real_qwen38_gate(), utc_now=clock),
                budget_registry=budget_reg,
                journal=journal,
                transport_credentials=creds_400,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            app_400 = compile_add_graph(deps_400)
            out_400 = await app_400.ainvoke(
                {
                    "session_id": "sess-cap-400",
                    "operation_id": "op-cap-400",
                    "form_ip": "192.0.2.77",
                    "form_user": host.allowed_user,
                    "form_description": "Проверка потолка 400",
                },
                config={"configurable": {"thread_id": "sess-cap-400"}},
            )
            client_400.assert_complete()
            assert out_400["close_reason"] == "model_limit"
            assert "__interrupt__" not in out_400
            assert budget_reg.get("sess-cap-400").used == 400  # type: ignore[union-attr]

            # Format was evaluated on the 400th send, but action was NOT executed!
            vals = read_dispatch_validations(engine, "sess-cap-400")
            assert len(vals) == 2
            last_val = vals[-1]
            assert last_val.format_valid == 1
            assert last_val.executed == 0
        finally:
            engine.dispose()


def test_row16_window_inlining_compatibility_ref_inline_and_nullable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Row 16c: Group H `Window` inlining compatibility in `dispatch.py` works with `$ref`, inline object, and nullable inline `['object','null']` / `anyOf` (both pre- and post-`H-P4`)."""

    def _extract_window_object_schema(params: dict[str, Any]) -> dict[str, Any]:
        defs = params.pop("$defs", None)
        if isinstance(defs, dict) and "Window" in defs:
            return copy.deepcopy(defs["Window"])
        win_prop = copy.deepcopy(params["properties"]["window"])
        if isinstance(win_prop.get("anyOf"), list):
            for branch in win_prop["anyOf"]:
                if isinstance(branch, dict) and (
                    branch.get("type") == "object" or "properties" in branch
                ):
                    return copy.deepcopy(branch)
        win_copy = copy.deepcopy(win_prop)
        win_copy["type"] = "object"
        return win_copy

    # 1. Verify current H schema enforces Pydantic model strictly.
    lp_handle = HANDLES_BY_NAME["host.load_profile"]
    orig_tool = lp_handle.tool_schema()
    orig_params = orig_tool["function"]["parameters"]
    model_cls, enforce_orig = _resolve_model_for_validation(
        "host.load_profile", orig_params, role="local_agent", validators=None
    )
    assert model_cls is lp_handle.arguments
    assert enforce_orig is True

    # 2. Construct explicit inlined (`no $defs / no $ref`) AND explicit `$defs` + `$ref` forms.
    inlined_lp_tool = copy.deepcopy(orig_tool)
    inlined_lp_params = inlined_lp_tool["function"]["parameters"]
    window_def = _extract_window_object_schema(inlined_lp_params)
    inlined_lp_params["properties"]["window"] = copy.deepcopy(window_def)

    ref_lp_tool = copy.deepcopy(inlined_lp_tool)
    ref_lp_params = ref_lp_tool["function"]["parameters"]
    ref_lp_params["$defs"] = {"Window": copy.deepcopy(window_def)}
    ref_win_prop: dict[str, Any] = {"$ref": "#/$defs/Window"}
    if isinstance(orig_params["properties"]["window"].get("description"), str):
        ref_win_prop["description"] = orig_params["properties"]["window"]["description"]
    ref_lp_params["properties"]["window"] = ref_win_prop

    # Patch Handle.tool_schema for this test to enforce explicit inlined output (works pre- & post-H-P4).
    orig_tool_schema_method = type(lp_handle).tool_schema

    def _mock_inlined_tool_schema(self: Any) -> dict[str, Any]:
        if self.name == "host.load_profile":
            return copy.deepcopy(inlined_lp_tool)
        if self.name == "host.log_errors":
            t = copy.deepcopy(orig_tool_schema_method(self))
            p = t["function"]["parameters"]
            w_def = _extract_window_object_schema(p)
            # Simulate nullable inlined window using type: ["object", "null"]
            nullable_win = copy.deepcopy(w_def)
            nullable_win["type"] = ["object", "null"]
            p["properties"]["window"] = nullable_win
            return t
        return orig_tool_schema_method(self)

    monkeypatch.setattr(type(lp_handle), "tool_schema", _mock_inlined_tool_schema)

    # `_resolve_model_for_validation` MUST return enforce_model=True for BOTH inlined AND canonical schema!
    _, enforce_inlined = _resolve_model_for_validation(
        "host.load_profile", inlined_lp_params, role="local_agent", validators=None
    )
    assert enforce_inlined is True
    _, enforce_canonical_still_ok = _resolve_model_for_validation(
        "host.load_profile", orig_params, role="local_agent", validators=None
    )
    assert enforce_canonical_still_ok is True

    # Validate bad & good arguments against BOTH inlined AND explicit `$defs/$ref` schemas!
    bad_start_msg = make_scripted_tool_reply(
        "host.load_profile",
        {
            "resource": "cpu",
            "window": {"start": ["2026-10-27T00:00:00Z"], "end": "2026-10-28T00:00:00Z"},
            "step": "hour",
        },
        call_id="win-bad-1",
    ).message
    for variant_tool in (inlined_lp_tool, ref_lp_tool):
        insp_bad = parse_reply_message(bad_start_msg, [variant_tool], role="local_agent")
        assert insp_bad.problem is not None
        assert insp_bad.problem.path == "window.start"
        assert insp_bad.format_valid is False

    bad_extra_msg = make_scripted_tool_reply(
        "host.load_profile",
        {
            "resource": "cpu",
            "window": {
                "start": "2026-10-27T00:00:00Z",
                "end": "2026-10-28T00:00:00Z",
                "tz": "UTC",
            },
            "step": "hour",
        },
        call_id="win-bad-2",
    ).message
    for variant_tool in (inlined_lp_tool, ref_lp_tool):
        insp_extra = parse_reply_message(bad_extra_msg, [variant_tool], role="local_agent")
        assert insp_extra.problem is not None
        assert insp_extra.problem.path == "window[extra:1]"

    good_msg = make_scripted_tool_reply(
        "host.load_profile",
        {
            "resource": "cpu",
            "window": {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"},
            "step": "hour",
        },
        call_id="win-ok",
    ).message
    for variant_tool in (inlined_lp_tool, ref_lp_tool):
        insp_good = parse_reply_message(good_msg, [variant_tool], role="local_agent")
        assert insp_good.passed_format_and_state is True
        assert insp_good.parsed_model is not None

    # Validate nullable inlined `host.log_errors` (`type: ["object", "null"]`)
    log_err_tool = HANDLES_BY_NAME["host.log_errors"].tool_schema()
    _, enforce_nullable = _resolve_model_for_validation(
        "host.log_errors",
        log_err_tool["function"]["parameters"],
        role="local_agent",
        validators=None,
    )
    assert enforce_nullable is True
    null_win_msg = make_scripted_tool_reply(
        "host.log_errors", {"unit": "nginx.service", "window": None}, call_id="win-null"
    ).message
    insp_null = parse_reply_message(null_win_msg, [log_err_tool], role="local_agent")
    assert insp_null.passed_format_and_state is True

    # Also check `anyOf` with inline object branch (another valid JSON Schema inlining form)
    anyof_tool = copy.deepcopy(orig_tool_schema_method(HANDLES_BY_NAME["host.log_errors"]))
    anyof_params = anyof_tool["function"]["parameters"]
    w_def_2 = _extract_window_object_schema(anyof_params)
    anyof_params["properties"]["window"] = {"anyOf": [w_def_2, {"type": "null"}]}
    bad_end_msg = make_scripted_tool_reply(
        "host.log_errors",
        {"unit": "nginx.service", "window": {"start": "2026-10-27T00:00:00Z"}},
        call_id="win-anyof-bad",
    ).message
    insp_anyof = parse_reply_message(bad_end_msg, [anyof_tool], role="local_agent")
    assert insp_anyof.problem is not None
    assert insp_anyof.problem.path == "window.end"

    # Also assert inspector catalog helper still yields all 12 insp.* cleanly
    assert len(available("inspector")) == 12


@pytest.mark.parametrize(
    "import_stmt",
    [
        "import stackhand.app.preflight, stackhand.agents",
        "import stackhand.app.api, stackhand.agents",
        "import stackhand.agents, stackhand.app.preflight, stackhand.app.api",
        "import stackhand.agents.add_graph, stackhand.app.graph_adapter",
    ],
)
def test_row16_no_circular_imports_across_all_module_orders(import_stmt: str) -> None:
    """Row 16d: Importing `add_graph`, `agents`, `app.preflight`, and `app.api` succeeds in every order."""
    proc = subprocess.run(
        [sys.executable, "-c", import_stmt],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Import failed for `{import_stmt}`:\n{proc.stderr}"

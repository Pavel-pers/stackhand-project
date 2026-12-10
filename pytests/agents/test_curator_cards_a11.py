"""Phase A-05 tests for Check Rows 8, 9, 10, 11, 12 (A11 Curator cycle, validation & manifest recheck).

Covers:
- Row 8: Missing `web` in `tags-full-desc` (diagnostic to inspector, curator never starts) AND
  missing `web` in `tags-short-desc` (diagnostic to curator, zero card & zero `wait_id`).
- Row 9: Cafe disambiguation on Tverskaya (neighbor in house 12): missing house number -> `QA` ->
  reply house 18 -> enters card; distinct addresses 12 & 18 -> immediate `confirmation` even with
  identical tags; 6th `QA` rejected by quota leaving `confirmation` and `deny`.
- Row 10: Word-count boundaries (4/5 `server-name`, 49/50 `short-desc`, 30/31 `tags-short-desc`)
  plus empty/whitespace values rejected without card or `wait_id`.
- Row 11: Real `H-P2` `HostReader.recheck_install_rights` denies unconfirmed `web` profile ->
  engineer sees Russian reason, `close_reason="deny"`, zero card & zero `wait_id`, `shown_cards==0`,
  host & SQLite unchanged; plus SSH drop during recheck -> `inspection_access_lost`.
- Row 12: 1 invalid `confirmation` + 2 shown cards + 1 more valid edit -> normal quota refusal,
  counters stay 3 attempts used / 2 shown cards, `last_card` does NOT trigger.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from langgraph.types import Command
from pydantic import SecretStr

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    AddGraphDeps,
    AddGraphState,
    CuratorQuotas,
    add_state_from_dict,
    add_state_to_dict,
    build_add_graph,
    compile_add_graph,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.schemas import CardEventData
from stackhand.app.servers import TransportCredentials
from stackhand.app.sessions import SessionManager
from stackhand.inference import TurnRunner, make_scripted_tool_reply

from .helpers_a05 import (
    admit_and_start_add_session,
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_sqlite_env,
    seed_server_for_fixture_host,
    send_add_remark,
    send_add_reply,
    step_utc_clock,
)


async def test_row08_missing_web_in_submit_blocks_curator_and_missing_web_in_confirmation_blocks_card(
    tmp_path: Path,
) -> None:
    """Row 8: Missing `web` in `tags-full-desc` keeps inspector active; missing `web` in `tags-short-desc` blocks card & wait_id."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row08_missing_web.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host", "web"))

            client = make_a05_client(
                [
                    # 1. Inspector submit omits `web` in tags-full-desc -> rejected; curator MUST NOT start!
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Веб-сервер с nginx.",
                            "tags": ["host", "web"],
                            "tags-full-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r8-sub-bad",
                    ),
                    # 2. Inspector fixes submit -> hands off to curator
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Веб-сервер с nginx.",
                            "tags": ["host", "web"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04",
                                "web": "nginx обслуживает site.local",
                            },
                        },
                        call_id="r8-sub-ok",
                    ),
                    # 3. Curator confirmation omits `web` in tags-short-desc -> rejected; NO card & NO wait_id!
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сайт компании",
                            "short-desc": "Веб-сервер корпоративного сайта",
                            "tags-short-desc": {"host": "Ubuntu 22.04"},
                        },
                        call_id="r8-card-bad",
                    ),
                    # 4. Curator fixes confirmation -> card 1 published cleanly!
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сайт компании",
                            "short-desc": "Веб-сервер корпоративного сайта",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04",
                                "web": "Сайт site.local на nginx",
                            },
                        },
                        call_id="r8-card-ok",
                    ),
                ],
                fixture_ref="row08-missing-web",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 10, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.60",
                description="Корпоративный сайт на nginx",
                operation_id="op-row08",
                applicable_profiles=("host", "web"),
            )
            client.assert_complete()

            # Turn 2 is STILL inspector (curator did NOT run after invalid submit!), with diagnostic for tags-full-desc.web
            insp_retry_sys = str(client.snapshots[1].messages[0].content)
            assert "Действие — submit" in insp_retry_sys
            assert "Поле — tags-full-desc.web" in insp_retry_sys
            assert "для тега отсутствует описание." in insp_retry_sys
            assert deps.resolved_inspector_instruction.text in insp_retry_sys

            # Turn 4 is curator retry with diagnostic for tags-short-desc.web (and confirmation remaining dropped 3->2!)
            cur_retry_sys = str(client.snapshots[3].messages[0].content)
            assert "Действие — confirmation" in cur_retry_sys
            assert "Поле — tags-short-desc.web" in cur_retry_sys
            assert "для тега отсутствует описание." in cur_retry_sys
            assert 'Осталось попыток — {"QA":5,"confirmation":2}' in cur_retry_sys

            # Only ONE card event was ever published (for the valid 2nd confirmation, revision=1)!
            snap = await mgr.get_snapshot(sid)
            assert snap.pending is not None and snap.pending.kind == "card"
            card_events = [ev.data for ev in snap.events if isinstance(ev.data, CardEventData)]
            assert len(card_events) == 1
            assert card_events[0].revision == 1
            assert card_events[0].wait_id == snap.pending.id
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row09_cafe_disambiguation_qa_vs_direct_confirmation_and_sixth_qa_refused(
    tmp_path: Path,
) -> None:
    """Row 9: Neighbor cafe at Tverskaya 12 -> (a) missing house# asks QA then includes 18 in card; (b) house 18 skips QA; (c) 6th QA refused."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row09_cafe.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-tver12",
                session_id="sess-tver12",
                server_id="srv-tver12",
                server_name="Кафе Тверская 12",
                ip="192.0.2.12",
                short_desc="Кассовый сервер кафе на Тверской, 12",
                full_desc="Linux-сервер кассы кафе на Тверской, 12.",
                tags=("host",),
                tags_short_desc={"host": "Linux, работает служба кассы."},
            )

            # --- Part A: New cafe WITHOUT house number -> QA -> reply house 18 -> enters card! ---
            client_a = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Кассовый сервер кафе на Тверской, служба кассы активна.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Linux, работает служба кассы."},
                        },
                        call_id="r9a-sub",
                    ),
                    make_scripted_tool_reply(
                        "QA",
                        {
                            "question": (
                                "Уже есть кассовый сервер кафе на Тверской, 12. "
                                "В каком доме находится кафе, которое вы добавляете?"
                            )
                        },
                        call_id="r9a-qa",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Кафе Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, работает служба кассы."},
                        },
                        call_id="r9a-card",
                    ),
                ],
                fixture_ref="row09a-cafe-qa",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 20, 0, tzinfo=UTC))
            deps_a = AddGraphDeps(
                turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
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
                    conn_ip="192.0.2.61",
                    description="Кассовый сервер кафе на Тверской",
                    operation_id="op-row09a",
                )
                snap_qa = await mgr_a.get_snapshot(sid_a)
                assert snap_qa.pending is not None and snap_qa.pending.kind == "question"
                await send_add_reply(mgr_a, sid_a, "У нового кафе дом 18", cmd_id="cmd-r9a-reply")
                client_a.assert_complete()

                snap_card_a = await mgr_a.get_snapshot(sid_a)
                assert snap_card_a.pending is not None and snap_card_a.pending.kind == "card"
                card_a = next(ev.data for ev in snap_card_a.events if ev.data.kind == "card")
                assert card_a.server_name == "Кафе Тверская 18"
                assert "18" in card_a.short_desc
            finally:
                await mgr_a.shutdown()

            # --- Part B: Distinct addresses 12 & 18 already known -> immediate confirmation (0 QA) even with identical tags! ---
            client_b = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Кассовый сервер кафе на Тверской, 18.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Linux, работает служба кассы."},
                        },
                        call_id="r9b-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Кафе Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, работает служба кассы."},
                        },
                        call_id="r9b-card",
                    ),
                ],
                fixture_ref="row09b-direct-confirm",
            )
            deps_b = AddGraphDeps(
                turn_runner=TurnRunner(client_b, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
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
                    conn_ip="192.0.2.62",
                    description="Кассовый сервер кафе на Тверской, 18",
                    operation_id="op-row09b",
                    create_cmd="cmd-open-r9b",
                )
                client_b.assert_complete()
                snap_b = await mgr_b.get_snapshot(sid_b)
                assert [ev for ev in snap_b.events if ev.data.kind == "question"] == []
                assert snap_b.pending is not None and snap_b.pending.kind == "card"
            finally:
                await mgr_b.shutdown()

            # --- Part C: 6th QA refused by quota, leaving `confirmation` and `deny` ---
            seeded_c = AddGraphState.from_admitted_form(
                thread_id="sess-row09c",
                form={
                    "conn-ip": "192.0.2.63",
                    "conn-user": host.allowed_user,
                    "description": "Кассовый сервер кафе на Тверской",
                },
                checklist="1. host",
                others=repo.build_curator_projection(
                    {
                        "full-desc": "Кассовый сервер кафе на Тверской.",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Linux, касса."},
                    }
                )["others"],
            )
            seeded_c.handoff_to_curator(
                {
                    "full-desc": "Кассовый сервер кафе на Тверской.",
                    "tags": ["host"],
                    "tags-full-desc": {"host": "Linux, касса."},
                }
            )
            seeded_c.curator_quotas = CuratorQuotas(qa_remaining=1, confirmation_remaining=3, shown_cards=0)

            client_c = make_a05_client(
                [
                    # 5th QA succeeds (qa_remaining: 1 -> 0)
                    make_scripted_tool_reply("QA", {"question": "Уточните адрес (5-й вопрос)?"}, call_id="r9c-q5"),
                    # 6th QA rejected by quota! Remaining available: ["confirmation", "deny"]
                    make_scripted_tool_reply("QA", {"question": "Ещё один вопрос (6-й)?"}, call_id="r9c-q6"),
                    # Curator falls back to valid confirmation
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Кафе Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r9c-card",
                    ),
                ],
                fixture_ref="row09c-6th-qa",
            )
            creds_c = TransportCredentials(
                ip="192.0.2.63",
                user=host.allowed_user,
                _ssh_key=SecretStr(host.user_key.export_private_key().decode("utf-8")),
                operation_id="op-row09c",
            )
            deps_c = AddGraphDeps(
                turn_runner=TurnRunner(client_c, get_real_qwen38_gate(), utc_now=clock),
                transport_credentials=creds_c,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            app_c = compile_add_graph(deps_c)
            cfg_c = {"configurable": {"thread_id": "sess-row09c"}}
            out_q5 = await app_c.ainvoke(
                {
                    "session_id": "sess-row09c",
                    "operation_id": "op-row09c",
                    "add_state": add_state_to_dict(seeded_c),
                },
                config=cfg_c,
            )
            q5_id = out_q5["__interrupt__"][0].value["wait_id"]
            out_card_c = await app_c.ainvoke(
                Command(resume={"type": "reply", "wait_id": q5_id, "text": "Дом 18"}),
                config=cfg_c,
            )
            client_c.assert_complete()
            assert out_card_c["__interrupt__"][0].value["kind"] == "card"

            # Verify diagnostic after 6th QA explicitly listed ["confirmation", "deny"]!
            sys_after_q6 = str(client_c.snapshots[2].messages[0].content)
            assert "Действие QA отклонено. Лимит исчерпан." in sys_after_q6
            assert 'Доступные действия — ["confirmation","deny"]' in sys_after_q6
        finally:
            engine.dispose()


async def test_row10_word_count_boundaries_and_empty_values_enforced(tmp_path: Path) -> None:
    """Row 10: Exact word bounds 4/5 (`server-name`), 49/50 (`short-desc`), 30/31 (`tags-short-desc`) + empty strings."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row10_word_bounds.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            words_4 = "Один два три четыре"
            words_5 = "Один два три четыре пять"
            words_49 = " ".join(f"слово{i}" for i in range(1, 50))
            words_50 = " ".join(f"слово{i}" for i in range(1, 51))
            words_30 = " ".join(f"тег{i}" for i in range(1, 31))
            words_31 = " ".join(f"тег{i}" for i in range(1, 32))

            # Run 1: Test 5 words (server-name) -> rejected, 50 words (short-desc) -> rejected, then valid (4, 49, 30) -> card 1!
            client_1 = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер проверки границ.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r10-sub1",
                    ),
                    # Invalid #1: 5 words in server-name (consumes attempt 1 of 3)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": words_5,
                            "short-desc": words_49,
                            "tags-short-desc": {"host": words_30},
                        },
                        call_id="r10-bad-name",
                    ),
                    # Invalid #2: 50 words in short-desc (consumes attempt 2 of 3)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": words_4,
                            "short-desc": words_50,
                            "tags-short-desc": {"host": words_30},
                        },
                        call_id="r10-bad-short",
                    ),
                    # Valid #3: exact upper boundaries (4, 49, 30) -> card revision 1!
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": words_4,
                            "short-desc": words_49,
                            "tags-short-desc": {"host": words_30},
                        },
                        call_id="r10-ok-max",
                    ),
                ],
                fixture_ref="row10-bounds-1",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 30, 0, tzinfo=UTC))
            deps_1 = AddGraphDeps(
                turn_runner=TurnRunner(client_1, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_1 = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps_1)),
            )
            try:
                sid_1, _ = await admit_and_start_add_session(
                    mgr_1,
                    host,
                    conn_ip="192.0.2.64",
                    description="Проверка границ 1",
                    operation_id="op-row10-1",
                    create_cmd="cmd-open-r10-1",
                )
                client_1.assert_complete()

                assert "Поле — server-name" in str(client_1.snapshots[2].messages[0].content)
                assert "требуется слов — 1–4." in str(client_1.snapshots[2].messages[0].content)
                assert "Поле — short-desc" in str(client_1.snapshots[3].messages[0].content)
                assert "требуется слов — 1–49." in str(client_1.snapshots[3].messages[0].content)

                snap_1 = await mgr_1.get_snapshot(sid_1)
                card_events_1 = [ev.data for ev in snap_1.events if isinstance(ev.data, CardEventData)]
                assert len(card_events_1) == 1
                assert card_events_1[0].server_name == words_4
                assert card_events_1[0].short_desc == words_49
                assert card_events_1[0].tags_short_desc == {"host": words_30}
            finally:
                await mgr_1.shutdown()

            # Run 2: Test 31 words (tags-short-desc.host) -> rejected, empty/whitespace server-name -> rejected, then valid!
            client_2 = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер проверки границ 2.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r10-sub2",
                    ),
                    # Invalid #1: 31 words in tags-short-desc.host
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": words_4,
                            "short-desc": words_49,
                            "tags-short-desc": {"host": words_31},
                        },
                        call_id="r10-bad-tag31",
                    ),
                    # Invalid #2: whitespace-only server-name ("   ") -> 0 words rejected!
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "   ",
                            "short-desc": "Описание",
                            "tags-short-desc": {"host": "Linux"},
                        },
                        call_id="r10-bad-empty",
                    ),
                    # Valid #3: 1 word each
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Узел",
                            "short-desc": "Описание",
                            "tags-short-desc": {"host": "Linux"},
                        },
                        call_id="r10-ok-min",
                    ),
                ],
                fixture_ref="row10-bounds-2",
            )
            deps_2 = AddGraphDeps(
                turn_runner=TurnRunner(client_2, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_2 = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(deps_2)),
            )
            try:
                sid_2, _ = await admit_and_start_add_session(
                    mgr_2,
                    host,
                    conn_ip="192.0.2.65",
                    description="Проверка границ 2",
                    operation_id="op-row10-2",
                    create_cmd="cmd-open-r10-2",
                )
                client_2.assert_complete()

                assert "Поле — tags-short-desc.host" in str(client_2.snapshots[2].messages[0].content)
                assert "требуется слов — 1–30." in str(client_2.snapshots[2].messages[0].content)
                assert "Поле — server-name" in str(client_2.snapshots[3].messages[0].content)
                assert "требуется слов — 1–4." in str(client_2.snapshots[3].messages[0].content)

                snap_2 = await mgr_2.get_snapshot(sid_2)
                card_events_2 = [ev.data for ev in snap_2.events if isinstance(ev.data, CardEventData)]
                assert len(card_events_2) == 1
                assert card_events_2[0].server_name == "Узел"
            finally:
                await mgr_2.shutdown()
        finally:
            engine.dispose()


async def test_row11_recheck_install_rights_denies_web_profile_no_card_no_wait_id(
    tmp_path: Path,
) -> None:
    """Row 11a: Real H-P2 `recheck_install_rights` fails on `web` -> engineer sees reason, `deny`, 0 cards, 0 wait_id, host/DB untouched."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row11_recheck_deny.sqlite")
    async with FixtureHost() as host:
        try:
            # Sudo ONLY permits `host`, NOT `web`! (Simulates web discovered during inspection or rights revoked)
            configure_inspection_host(host, allowed_profiles=("host",))

            client = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Сервер сайта на nginx.",
                            "tags": ["host", "web"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04.",
                                "web": "nginx обслуживает shop.example.com.",
                            },
                        },
                        call_id="r11-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Магазин веб",
                            "short-desc": "Веб-сервер магазина на nginx",
                            "tags-short-desc": {
                                "host": "Ubuntu 22.04.",
                                "web": "Сайт shop.example.com.",
                            },
                        },
                        call_id="r11-card",
                    ),
                ],
                fixture_ref="row11-recheck-deny",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 40, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.66",
                description="Сервер сайта",
                operation_id="op-row11a",
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "deny"
            assert snap.pending is None

            # ZERO card events published and ZERO wait_id created!
            assert [ev for ev in snap.events if ev.data.kind == "card"] == []

            # Engineer received clear Russian reason naming `web` / install rights!
            sys_msgs = [
                ev.data.text
                for ev in snap.events
                if ev.data.kind == "message" and ev.data.speaker == "system"
            ]
            assert len(sys_msgs) == 1
            assert "web" in sys_msgs[0]
            assert "прав" in sys_msgs[0].lower()
            assert "Карточка не показана" in sys_msgs[0]

            # Journal recorded `recheck_install_rights` rejected; `shown_cards` remained 0!
            add_steps = journal.list_events(scope_kind="session", scope_id=sid, kind="add.step")
            assert any(
                e.payload["step"] == "recheck_install_rights" and e.payload["outcome"] == "rejected"
                for e in add_steps
            )
            assert not any(
                e.payload["step"] == "card" and e.payload["outcome"] == "shown"
                for e in add_steps
            )
            assert len(host.write_operations) == 0
            assert len(repo.list_servers_public()) == 0
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row11_recheck_install_rights_ssh_drop_closes_inspection_access_lost(
    tmp_path: Path,
) -> None:
    """Row 11b: SSH drop during `recheck_install_rights` closes with `inspection_access_lost` and zero card."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row11_recheck_drop.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            # Drop SSH connection when `id -u` runs during recheck_install_rights!
            host.drop_on_commands.add("/usr/bin/id -u")

            client = make_a05_client(
                [
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Linux-сервер.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r11b-sub",
                    ),
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Сервер БД",
                            "short-desc": "Linux-сервер приложения",
                            "tags-short-desc": {"host": "Ubuntu 22.04."},
                        },
                        call_id="r11b-card",
                    ),
                ],
                fixture_ref="row11b-recheck-drop",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 45, 0, tzinfo=UTC))
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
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
                conn_ip="192.0.2.67",
                description="Linux-сервер",
                operation_id="op-row11b",
            )
            client.assert_complete()

            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "inspection_access_lost"
            assert [ev for ev in snap.events if ev.data.kind == "card"] == []
            assert len(repo.list_servers_public()) == 0
        finally:
            await mgr.shutdown()
            engine.dispose()


async def test_row12_one_invalid_plus_two_shown_gives_normal_quota_refusal_not_last_card(
    tmp_path: Path,
) -> None:
    """Row 12: 1 invalid `confirmation` + 2 shown cards + 1 more valid edit -> normal quota refusal, counters 3 used & 2 shown, NO `last_card`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row12_3_and_2.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))

            client = make_a05_client(
                [
                    # 1. Inspector submit
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Кассовый сервер кафе на Тверской, 18.",
                            "tags": ["host"],
                            "tags-full-desc": {"host": "Linux, касса."},
                        },
                        call_id="r12-sub",
                    ),
                    # 2. Invalid confirmation #1 (5 words in server-name): confirmation_remaining 3->2, shown_cards stays 0
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Слишком длинное название нового сервера",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r12-c-inv",
                    ),
                    # 3. Valid confirmation #2 -> shown card #1 (confirmation_remaining 2->1, shown_cards=1)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Кафе Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r12-c1",
                    ),
                    # 4. After remark #1 -> Valid confirmation #3 -> shown card #2 (confirmation_remaining 1->0, shown_cards=2)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Касса Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r12-c2",
                    ),
                    # 5. After remark #2 (on 2nd shown card!) -> Valid confirmation #4 -> NORMAL QUOTA REFUSAL (NOT last_card!)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Касса Тверская 18",
                            "short-desc": "Основной кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, касса."},
                        },
                        call_id="r12-c3-over",
                    ),
                    # 6. Curator closes with deny after seeing quota refusal
                    make_scripted_tool_reply(
                        "deny",
                        {"reason": "Попытки редактирования карточки исчерпаны. Добавление отменено."},
                        call_id="r12-deny",
                    ),
                ],
                fixture_ref="row12-3-used-2-shown",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 9, 50, 0, tzinfo=UTC))
            deps = AddGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, _ = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.68",
                description="Кассовый сервер кафе на Тверской, 18",
                operation_id="op-row12",
            )

            # Card #1 shown
            await send_add_remark(mgr, sid, "Назовите сервер «Касса Тверская 18»", cmd_id="cmd-r12-rem1")
            # Card #2 shown
            await send_add_remark(mgr, sid, "Добавьте слово Основной в описание", cmd_id="cmd-r12-rem2")
            client.assert_complete()

            # Verify turn 6 (after 4th confirmation) received NORMAL quota refusal (NOT last_card!)
            sys_turn6 = str(client.snapshots[5].messages[0].content)
            assert "Действие confirmation отклонено. Лимит исчерпан." in sys_turn6
            assert "Новая карточка не показывается." not in sys_turn6
            assert 'Осталось попыток — {"QA":5,"confirmation":0}' in sys_turn6
            assert 'Доступные действия — ["QA","deny"]' in sys_turn6

            # Verify final snapshot: closed with `deny` (NEVER `last_card`!), exactly 2 shown cards!
            snap = await mgr.get_snapshot(sid)
            assert snap.closed is not None
            assert snap.closed.reason == "deny"
            card_events = [ev.data for ev in snap.events if isinstance(ev.data, CardEventData)]
            assert [ev.revision for ev in card_events] == [1, 2]

            # Verify checkpointed counters: confirmation_remaining==0 (3 attempts used), shown_cards==2!
            cp = runner.checkpointer.get_tuple({"configurable": {"thread_id": sid}})
            assert cp is not None
            add_st = add_state_from_dict(cp.checkpoint["channel_values"]["add_state"])
            assert add_st.curator_quotas.confirmation_remaining == 0
            assert add_st.curator_quotas.shown_cards == 2
            assert add_st.curator_branch == "initial"
        finally:
            await mgr.shutdown()
            engine.dispose()

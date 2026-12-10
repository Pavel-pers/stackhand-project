"""Phase A-04 tests for A08 sequential polling and all 4 escalation outcomes.

Covers Check Rows from `docs/plans/A/A-04.md`:
- Row 5: `wrong_addressee` -> sequential delegate to second suitable server with distinct `run_id`,
  exact `parent_call_id == delegate.call_id`, identical `[start, end)` window, and isolated history.
- Row 6: `no_template` -> `reject` listing available checks on the server; parent history contains
  zero raw reads or local thinking.
- Row 7: `ambiguous` -> Question B (`ask-user`) with options -> `reply` -> fresh `delegate` with
  engineer's choice, new `run_id`, empty agent history, and fresh 20 read attempts.
- Row 8: Two servers — 1st succeeds, 2nd fails 2 real SSH attempts via `HostReader.before_delegate` ->
  `tool.finished(outcome='error', error.code='infra')` with ZERO `agent.started`, followed by Question C
  carrying 1st server facts, failure/subcode, possible causes, and continuation options; plus default
  5 s retry pause & zero-sudo verification.
- Row 9: After a successful real read, next handle returns real `infra/permission-denied` -> agent
  immediately calls `escalate('infra', ...)` with ZERO retry of the failed read -> Question C.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import asyncssh
import pytest
from langchain_core.messages import ToolMessage

from pytests.handles._ssh_fixture import FixtureHost, get_unused_localhost_port
from stackhand.agents import (
    WorkGraphDeps,
    build_work_graph,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.sessions import SessionManager
from stackhand.handles import (
    Arguments,
    HostReader,
    HostRuntimeContext,
    Observation,
    Window,
)
from stackhand.inference import TurnRunner, make_scripted_tool_reply

from .helpers_a04 import (
    configure_host_now_resources,
    get_real_qwen38_gate,
    make_fixed_host_context,
    make_fixture_connection_factory,
    make_i06_client,
    make_sqlite_env,
    run_work_prompt,
    seed_server_for_fixture_host,
    send_work_reply,
    snapshot_messages,
    snapshot_questions,
    step_utc_clock,
)


async def test_row05_wrong_addressee_sequential_re_delegation_same_window_and_isolation(
    tmp_path: Path,
) -> None:
    """Row 5: First agent returns `wrong_addressee` -> second server polled sequentially with same window."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row05_wrong_addr.sqlite")
    async with FixtureHost() as host_a, FixtureHost() as host_b:
        try:
            seed_server_for_fixture_host(
                repo,
                host_a,
                operation_id="op-a",
                session_id="sess-add-a",
                server_id="srv-web-a",
                server_name="web-a",
                ip="192.0.2.11",
                short_desc="Веб-сервер портала А",
                full_desc="FULL-DESC-WEB-A: обслуживает только static.example.",
                tags=("host", "web"),
            )
            seed_server_for_fixture_host(
                repo,
                host_b,
                operation_id="op-b",
                session_id="sess-add-b",
                server_id="srv-web-b",
                server_name="web-b",
                ip="192.0.2.12",
                short_desc="Веб-сервер портала Б",
                full_desc="FULL-DESC-WEB-B: обслуживает shop.example.",
                tags=("host", "web"),
            )

            seen_windows: list[dict[str, str]] = []

            async def type_a_hook(
                name: str,
                args: Arguments,
                reader: HostReader | None,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation | None:
                _ = (reader, ctx, timeout_s)
                if name == "web.errors":
                    dumped = args.model_dump(by_alias=True, mode="json")
                    seen_windows.append(dumped["window"])
                    return Observation(
                        data=[{"site": "shop.example", "status": 502, "count": 7}],
                        period=Window(**dumped["window"]),
                        warnings=[],
                        truncated=False,
                    )
                return None

            win_str = "start=2026-12-06T00:00:00+03:00, end=2026-12-07T00:00:00+03:00"
            client = make_i06_client(
                [
                    # 1. Orchestrator delegates to web-a first
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-a",
                            "prompt": f"Проверьте ошибки HTTP для shop.example за {win_str}.",
                        },
                        call_id="del-web-a",
                    ),
                    # 2. web-a agent escalates wrong_addressee (with private thinking marker!)
                    make_scripted_tool_reply(
                        "escalate",
                        {
                            "kind": "wrong_addressee",
                            "text": "На web-a нет сайта shop.example (обслуживается только static.example).",
                        },
                        call_id="esc-wrong-a",
                        thinking="PRIVATE-THINKING-AGENT-A",
                    ),
                    # 3. Orchestrator sequentially delegates to web-b with exact same [start, end)
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-b",
                            "prompt": f"Проверьте ошибки HTTP для shop.example за {win_str}.",
                        },
                        call_id="del-web-b",
                    ),
                    # 4. web-b agent reads web.errors over exact same window
                    make_scripted_tool_reply(
                        "web.errors",
                        {
                            "window": {
                                "start": "2026-12-06T00:00:00+03:00",
                                "end": "2026-12-07T00:00:00+03:00",
                            }
                        },
                        call_id="web-err-b",
                    ),
                    # 5. web-b agent answers
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-b по журналу ошибок сайта shop.example за "
                                "2026-12-06 00:00–2026-12-07 00:00 МСК зафиксировано 7 ошибок HTTP 502."
                            )
                        },
                        call_id="ans-b",
                    ),
                    # 6. Orchestrator replies to user
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "Сайт shop.example обслуживается на web-b. По журналу ошибок HTTP за "
                                "6 декабря 2026 (00:00–00:00 МСК) зафиксировано 7 ошибок 502."
                            )
                        },
                        call_id="user-r5",
                    ),
                ],
                fixture_ref="row05-wrong-addressee",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                type_a_handler=type_a_hook,
                connection_factory=make_fixture_connection_factory(
                    {"192.0.2.11": host_a, "192.0.2.12": host_b}
                ),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Сколько ошибок было у shop.example вчера по Москве?")
            client.assert_complete()

            # Verify exact event order & (run_id, parent_call_id) correlation!
            events = journal.list_events(scope_kind="session", scope_id=sid)
            ag_starts = [e for e in events if e.kind == "agent.started"]
            ag_finishes = [e for e in events if e.kind == "agent.finished"]
            assert len(ag_starts) == 2 and len(ag_finishes) == 2

            run_a, run_b = ag_starts[0].run_id, ag_starts[1].run_id
            assert run_a is not None and run_b is not None and run_a != run_b
            assert ag_starts[0].parent_call_id == "del-web-a"
            assert ag_starts[0].server_id == "srv-web-a"
            assert ag_finishes[0].run_id == run_a
            assert ag_finishes[0].payload["result"]["kind"] == "wrong_addressee"

            assert ag_starts[1].parent_call_id == "del-web-b"
            assert ag_starts[1].server_id == "srv-web-b"
            assert ag_finishes[1].run_id == run_b
            assert ag_finishes[1].payload["result"]["action"] == "answer"

            # Strictly sequential: agent A finished & del-web-a finished BEFORE del-web-b started!
            del_a_fin_seq = next(
                e.seq for e in events if e.kind == "tool.finished" and e.call_id == "del-web-a"
            )
            del_b_start_seq = next(
                e.seq for e in events if e.kind == "tool.started" and e.call_id == "del-web-b"
            )
            assert ag_starts[0].seq < ag_finishes[0].seq < del_a_fin_seq < del_b_start_seq < ag_starts[1].seq

            # Same window passed to both & agent B never saw agent A's full-desc or thinking!
            assert seen_windows == [
                {"start": "2026-12-06T00:00:00+03:00", "end": "2026-12-07T00:00:00+03:00"}
            ]
            agent_b_body = client.snapshots[3].prepared.body.decode("utf-8")
            assert "FULL-DESC-WEB-B" in agent_b_body
            assert "FULL-DESC-WEB-A" not in agent_b_body
            assert "PRIVATE-THINKING-AGENT-A" not in agent_b_body
            assert win_str in agent_b_body
        finally:
            engine.dispose()


async def test_row06_no_template_reject_with_capabilities_and_no_raw_leak(tmp_path: Path) -> None:
    """Row 6: Agent returns `no_template` -> orchestrator emits `reject` listing checks; 0 raw leaks."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row06_no_template.sqlite")
    async with FixtureHost() as host:
        try:
            configure_host_now_resources(host, top_process="RAW-PROC-MARKER-R6")
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-1c",
                session_id="sess-add-1c",
                server_id="srv-1c",
                server_name="srv-1c",
                ip="192.0.2.30",
                short_desc="Сервер Linux с 1С",
                full_desc="Сервер 1С на Linux (неподдерживаемое приложение 1С).",
                tags=("host", "unsupported:1c"),
                tags_short_desc={"host": "Linux-хост", "unsupported:1c": "Сервер 1С (без диагностики внутри)"},
                tags_full_desc={"host": "Ubuntu 24.04", "unsupported:1c": "Платформа 1С:Предприятие"},
            )

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "srv-1c", "prompt": "Проверьте активные сеансы внутри 1С на srv-1c."},
                        call_id="del-1c",
                    ),
                    # Local agent does a real read first (so we prove raw read stays out of parent history!)
                    make_scripted_tool_reply(
                        "host.now_resources",
                        {},
                        call_id="read-1c-1",
                        thinking="LOCAL-THINKING-MARKER-R6",
                    ),
                    make_scripted_tool_reply(
                        "escalate",
                        {
                            "kind": "no_template",
                            "text": (
                                "На srv-1c нет ручки для просмотра сеансов внутри 1С. "
                                "Доступны проверки ОС (тег host): загрузка CPU/памяти/дисков, "
                                "тома, службы, входы, планировщик, бэкапы, системные журналы."
                            ),
                        },
                        call_id="esc-notpl",
                        thinking="LOCAL-THINKING-ESC-R6",
                    ),
                    make_scripted_tool_reply(
                        "reject",
                        {
                            "text": (
                                "Диагностика сеансов внутри 1С не поддерживается. На сервере srv-1c "
                                "доступны проверки ОС: загрузка CPU и памяти, место на дисках, "
                                "события служб, входы в ОС, задания планировщика, файлы бэкапов и журналы."
                            )
                        },
                        call_id="rej-r6",
                    ),
                ],
                fixture_ref="row06-no-template",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory({"192.0.2.30": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Покажи активные сеансы внутри 1С на srv-1c")
            client.assert_complete()

            # Verify local agent had ONLY 15 host handles + answer + escalate (0 unsupported:1c handles!).
            local_tools = [t["function"]["name"] for t in client.snapshots[1].tools]
            assert len(local_tools) == 17  # 15 host.* + answer + escalate
            assert all(n.startswith("host.") or n in {"answer", "escalate"} for n in local_tools)

            # Verify parent orchestrator history received ONLY the single delegate ToolMessage (no raw read/thinking!).
            orch_turn2 = client.snapshots[3]
            orch_tmsgs = [m for m in orch_turn2.messages if isinstance(m, ToolMessage)]
            assert len(orch_tmsgs) == 1
            assert orch_tmsgs[0].name == "delegate"
            assert orch_tmsgs[0].tool_call_id == "del-1c"
            del_payload = json.loads(str(orch_tmsgs[0].content))
            assert del_payload["action"] == "escalate" and del_payload["kind"] == "no_template"

            orch_body = orch_turn2.prepared.body.decode("utf-8")
            assert "RAW-PROC-MARKER-R6" not in orch_body
            assert "LOCAL-THINKING-MARKER-R6" not in orch_body
            assert "LOCAL-THINKING-ESC-R6" not in orch_body

            # Final reply is reject enumerating available server checks.
            snap = await mgr.get_snapshot(sid)
            assistant_msgs = snapshot_messages(snap, speaker="assistant")
            assert "доступны проверки ОС" in assistant_msgs[0]
            assert "CPU" in assistant_msgs[0] and "журналы" in assistant_msgs[0]
        finally:
            engine.dispose()


async def test_row07_ambiguous_question_b_reply_launches_fresh_run_20_reads(tmp_path: Path) -> None:
    """Row 7: `ambiguous` -> Question B with options -> `reply` -> fresh run (empty history, 20 reads)."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row07_ambiguous.sqlite")
    async with FixtureHost() as host:
        try:
            configure_host_now_resources(host, top_process="RAW-RUN1-PROC-AMB")
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-amb",
                session_id="sess-add-amb",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер с двумя сайтами",
                full_desc="Сервер web-01 обслуживает два HTTPS-сайта: portal и shop.",
                tags=("host", "web"),
            )

            cert_calls: list[str | None] = []

            async def type_a_or_override(
                name: str,
                args: Arguments,
                reader: HostReader | None,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation | None:
                _ = (reader, ctx, timeout_s)
                if name == "web.errors":
                    dumped = args.model_dump(by_alias=True, mode="json")
                    cert_calls.append("portal")
                    return Observation(
                        data=[{"site": "portal", "status": 500, "count": 3}],
                        period=Window(**dumped["window"]),
                        warnings=[],
                        truncated=False,
                    )
                return None

            client = make_i06_client(
                [
                    # Run 1: delegate -> real read -> escalate(ambiguous)
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверьте ошибки сайта за последний час."},
                        call_id="del-amb-1",
                    ),
                    make_scripted_tool_reply(
                        "host.now_resources",
                        {},
                        call_id="read-amb-1",
                        thinking="THINKING-FROM-RUN-1-MUST-NOT-LEAK",
                    ),
                    make_scripted_tool_reply(
                        "escalate",
                        {
                            "kind": "ambiguous",
                            "text": (
                                "На web-01 два сайта: portal и shop. Уточните, по какому из них "
                                "нужно проверить ошибки HTTP."
                            ),
                        },
                        call_id="esc-amb-1",
                    ),
                    # Orchestrator asks Question B
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "На сервере web-01 размещены два сайта: 1) portal, 2) shop. "
                                "Какой именно сайт проверить?"
                            )
                        },
                        call_id="ask-b-1",
                    ),
                    # After reply -> new delegate containing engineer's choice
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": (
                                "Инженер выбрал сайт portal. Проверьте ошибки HTTP сайта portal "
                                "за start=2026-12-07T09:00:00Z, end=2026-12-07T10:00:00Z."
                            ),
                        },
                        call_id="del-amb-2",
                    ),
                    # Run 2: fresh history, 20 reads remaining!
                    make_scripted_tool_reply(
                        "web.errors",
                        {
                            "window": {
                                "start": "2026-12-07T09:00:00Z",
                                "end": "2026-12-07T10:00:00Z",
                            }
                        },
                        call_id="err-amb-2",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-01 по журналу ошибок сайта portal за "
                                "2026-12-07 09:00–10:00 UTC зафиксировано 3 ошибки HTTP 500."
                            )
                        },
                        call_id="ans-amb-2",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 для сайта portal по журналу ошибок HTTP за "
                                "2026-12-07 09:00–10:00 UTC зафиксировано 3 ошибки 500."
                            )
                        },
                        call_id="user-amb-2",
                    ),
                ],
                fixture_ref="row07-ambiguous",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                type_a_handler=type_a_or_override,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Проверь ошибки сайта на web-01")
            snap_q = await mgr.get_snapshot(sid)
            assert snap_q.pending is not None and snap_q.pending.kind == "question"
            q_texts = snapshot_questions(snap_q)
            assert len(q_texts) == 1
            assert "portal" in q_texts[0] and "shop" in q_texts[0]

            # Engineer selects portal -> resumes orchestrator -> launches fresh run 2!
            await send_work_reply(mgr, sid, "Проверьте сайт portal")
            client.assert_complete()

            # Verify Run 2's FIRST ModelInput (snapshot index 5):
            # - Contains engineer's choice ('portal') in delegation prompt
            # - Completely empty history (only SystemMessage + task HumanMessage, 0 prior ToolMessages!)
            # - Fresh 20 read attempts ('{"read":20}')
            # - ZERO trace of Run 1's raw output or thinking!
            run2_first = client.snapshots[5]
            assert len(run2_first.messages) == 2
            assert '{"read":20}' in str(run2_first.messages[0].content)
            assert "portal" in str(run2_first.messages[1].content)
            run2_body = run2_first.prepared.body.decode("utf-8")
            assert "RAW-RUN1-PROC-AMB" not in run2_body
            assert "THINKING-FROM-RUN-1-MUST-NOT-LEAK" not in run2_body

            # Distinct run_ids linked to del-amb-1 and del-amb-2!
            ag_starts = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")
            assert len(ag_starts) == 2
            assert ag_starts[0].run_id != ag_starts[1].run_id
            assert ag_starts[0].parent_call_id == "del-amb-1"
            assert ag_starts[1].parent_call_id == "del-amb-2"
        finally:
            engine.dispose()


async def test_row08_two_servers_second_fails_two_real_ssh_attempts_no_agent_started_question_c(
    tmp_path: Path,
) -> None:
    """Row 8: Server 1 answers, Server 2 fails 2 real SSH attempts -> `tool.finished(infra)`, 0 `agent.started`, Q-C."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row08_ssh_fail.sqlite")
    async with FixtureHost() as host1, FixtureHost() as host2:
        try:
            configure_host_now_resources(host1, cpu_busy_ticks=31, cpu_total_ticks=100, top_process="app1")
            # Seed host2 with a DIFFERENT valid Ed25519 key that host2 rejects -> real auth-rejected (2 attempts)!
            wrong_key_pem = asyncssh.generate_private_key("ssh-ed25519").export_private_key().decode("utf-8")

            seed_server_for_fixture_host(
                repo,
                host1,
                operation_id="op-s1",
                session_id="sess-add-s1",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.11",
                short_desc="Первый веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )
            seed_server_for_fixture_host(
                repo,
                host2,
                operation_id="op-s2",
                session_id="sess-add-s2",
                server_id="srv-web-02",
                server_name="web-02",
                ip="192.0.2.12",
                short_desc="Второй веб-сервер",
                full_desc="Сервер web-02.",
                tags=("host",),
                override_ssh_key=wrong_key_pem,
            )

            client = make_i06_client(
                [
                    # 1. Delegate to web-01 (succeeds)
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверьте текущую загрузку CPU на web-01."},
                        call_id="del-s1",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="read-s1"),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-01 2026-12-07 в 10:00 UTC разовая проверка ресурсов "
                                "показала загрузку CPU 31 %, ведущий процесс — app1."
                            )
                        },
                        call_id="ans-s1",
                    ),
                    # 2. Delegate to web-02 -> fails 2 real SSH attempts BEFORE local agent starts!
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-02", "prompt": "Проверьте текущую загрузку CPU на web-02."},
                        call_id="del-s2",
                    ),
                    # 3. Orchestrator sees infra/auth-rejected immediately and asks Question C
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "По web-01 данные получены: 2026-12-07 в 10:00 UTC разовая проверка "
                                "ресурсов показала CPU 31 % (процесс app1). "
                                "К web-02 не удалось подключиться по SSH (ошибка auth-rejected — ключ "
                                "или учётка отклонены). Возможные причины: ключ отозван или изменена учётка. "
                                "Как продолжить: 1) выдать результат только по web-01, 2) повторить позже, "
                                "или 3) удалить web-02 и добавить его заново с актуальным ключом?"
                            )
                        },
                        call_id="ask-c-1",
                    ),
                    # 4. Engineer chooses partial answer -> answer-user with ONLY confirmed web-01 facts
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 2026-12-07 в 10:00 UTC разовая проверка ресурсов показала "
                                "загрузку CPU 31 % (ведущий процесс app1). По web-02 данные не получены "
                                "из-за отказа SSH-аутентификации (auth-rejected)."
                            )
                        },
                        call_id="user-r8",
                    ),
                ],
                fixture_ref="row08-ssh-fail",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory(
                    {"192.0.2.11": host1, "192.0.2.12": host2}
                ),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.02,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Какая загрузка CPU сейчас на web-01 и web-02?")

            # Verify REAL HostReader.before_delegate made EXACTLY 2 SSH attempts to host2, 0 sudo, 0 reads!
            assert len(host2.auth_attempts) == 2
            assert host2.commands == []
            assert host2.sftp_ops == []

            # Verify journal: ONLY 1 agent.started (for del-s1); ZERO agent.started/finished for del-s2!
            ag_starts = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")
            assert len(ag_starts) == 1
            assert ag_starts[0].parent_call_id == "del-s1"

            # Verify del-s2 recorded tool.finished(outcome='error', error.code='infra', subcode='auth-rejected', run_id=None)
            del_s2_replay = journal.extract_replay_tool_record(
                sid,
                run_id=None,
                call_id="del-s2",
                expected_name="delegate",
                expected_args={
                    "server-name": "web-02",
                    "prompt": "Проверьте текущую загрузку CPU на web-02.",
                },
            )
            assert del_s2_replay.outcome == "error"
            assert del_s2_replay.error is not None
            assert del_s2_replay.error["code"] == "infra"
            assert del_s2_replay.error["subcode"] == "auth-rejected"

            # Verify orchestrator received infra error on exact tool_call_id='del-s2' & emitted Question C!
            orch_tmsgs = [m for m in client.snapshots[4].messages if isinstance(m, ToolMessage)]
            assert [m.tool_call_id for m in orch_tmsgs] == ["del-s1", "del-s2"]
            err_for_s2 = json.loads(str(orch_tmsgs[1].content))
            assert err_for_s2["code"] == "infra" and err_for_s2["subcode"] == "auth-rejected"

            snap_q = await mgr.get_snapshot(sid)
            assert snap_q.pending is not None and snap_q.pending.kind == "question"
            q_text = snapshot_questions(snap_q)[0]
            assert "31 %" in q_text
            assert "auth-rejected" in q_text
            assert "удалить web-02" in q_text

            # Resume with partial-answer choice
            await send_work_reply(mgr, sid, "Дайте результат по имеющимся данным")
            client.assert_complete()
        finally:
            engine.dispose()


async def test_row08_refused_port_and_default_five_second_retry_delay_zero_sudo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify default `WorkGraphDeps.ssh_retry_delay_s == 5.0` is passed to `HostReader` (2 attempts, 5s pause, 0 sudo)."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row08_5s_delay.sqlite")
    async with FixtureHost() as host:
        try:
            closed_port = get_unused_localhost_port()
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-unreachable",
                session_id="sess-add-unr",
                server_id="srv-down",
                server_name="srv-down",
                ip="192.0.2.55",
                short_desc="Недоступный сервер",
                full_desc="Сервер srv-down.",
                tags=("host",),
            )

            recorded_sleeps: list[float] = []
            import stackhand.handles.ssh as ssh_mod

            async def fake_sleep(delay: float) -> None:
                recorded_sleeps.append(delay)

            monkeypatch.setattr(ssh_mod.asyncio, "sleep", fake_sleep)

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "srv-down", "prompt": "Проверь CPU."},
                        call_id="del-down",
                    ),
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "Сервер srv-down недоступен по SSH (unreachable). "
                                "Возможна сетевая проблема. Повторить позже или проверить доступ?"
                            )
                        },
                        call_id="ask-down",
                    ),
                ],
                fixture_ref="row08-default-5s",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            # Do NOT override ssh_retry_delay_s -> verifies canonical default 5.0 seconds!
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory(
                    {"192.0.2.55": host},
                    port_overrides_by_ip={"192.0.2.55": closed_port},
                ),
                utc_now=clock,
            )
            assert deps.ssh_retry_delay_s == 5.0

            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )
            sid = await run_work_prompt(mgr, "Проверь srv-down")
            client.assert_complete()

            # Exactly 1 non-zero pause of 5.0 seconds between attempt 1 and attempt 2!
            assert [s for s in recorded_sleeps if s > 0] == [5.0]
            assert journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started") == []
            replay = journal.extract_replay_tool_record(
                sid,
                run_id=None,
                call_id="del-down",
                expected_name="delegate",
                expected_args={"server-name": "srv-down", "prompt": "Проверь CPU."},
            )
            assert replay.outcome == "error"
            assert replay.error is not None and replay.error["code"] == "infra"
            assert replay.error["subcode"] == "unreachable"
        finally:
            engine.dispose()


async def test_row09_handle_infra_permission_denied_immediate_escalate_zero_retry_question_c(
    tmp_path: Path,
) -> None:
    """Row 9: Real read succeeds, next read hits `infra/permission-denied` -> immediate `escalate('infra')` -> Q-C."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row09_perm_denied.sqlite")
    async with FixtureHost() as host:
        try:
            configure_host_now_resources(host, cpu_busy_ticks=24, cpu_total_ticks=100, top_process="worker")
            host.write_fixture_file("/var/log/protected.log", "2026-12-07T09:30:00Z ERROR secret\n")
            host.denied_stat_paths.add("/var/log/protected.log")

            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-perm",
                session_id="sess-add-perm",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01, журнал приложения в /var/log/protected.log.",
                tags=("host",),
            )

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": (
                                "Проверьте текущую загрузку CPU и ошибки в /var/log/protected.log "
                                "за 2026-12-07T09:00:00Z..2026-12-07T10:00:00Z."
                            ),
                        },
                        call_id="del-r9",
                    ),
                    # 1. First read succeeds over real AsyncSSH
                    make_scripted_tool_reply("host.now_resources", {}, call_id="read-ok-1"),
                    # 2. Second read hits real SFTP permission-denied!
                    make_scripted_tool_reply(
                        "host.log_excerpt",
                        {
                            "path": "/var/log/protected.log",
                            "filter": "ERROR",
                            "max_lines": 20,
                            "window": {
                                "start": "2026-12-07T09:00:00Z",
                                "end": "2026-12-07T10:00:00Z",
                            },
                        },
                        call_id="read-denied-2",
                    ),
                    # 3. Agent immediately escalates with kind='infra', subcode, and already gathered CPU facts (0 retries!)
                    make_scripted_tool_reply(
                        "escalate",
                        {
                            "kind": "infra",
                            "text": (
                                "Собранные факты на web-01: 2026-12-07 в 10:00 UTC разовая проверка "
                                "ресурсов показала CPU 24 % (процесс worker). При чтении /var/log/protected.log "
                                "получена ошибка infra/permission-denied (нет прав на чтение файла)."
                            ),
                        },
                        call_id="esc-infra-3",
                    ),
                    # 4. Orchestrator asks Question C
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "На web-01 удалось измерить ресурсы (2026-12-07 10:00 UTC: CPU 24 %, "
                                "процесс worker), но чтение /var/log/protected.log отклонено "
                                "(permission-denied — недостаточно прав учётки). Показать только "
                                "собранные данные или вы обновите права/учётку?"
                            )
                        },
                        call_id="ask-c-r9",
                    ),
                ],
                fixture_ref="row09-perm-denied",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
            )

            sid = await run_work_prompt(mgr, "Проверь CPU и журнал /var/log/protected.log на web-01")
            client.assert_complete()

            # Verify host.log_excerpt was called EXACTLY ONCE (no retry after infra/permission-denied!).
            tool_fin = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.finished")
            excerpt_events = [e for e in tool_fin if e.payload["name"] == "host.log_excerpt"]
            assert len(excerpt_events) == 1
            assert excerpt_events[0].payload["outcome"] == "error"
            assert excerpt_events[0].payload["error"]["code"] == "infra"
            assert excerpt_events[0].payload["error"]["subcode"] == "permission-denied"

            # Verify local agent's 3rd turn saw the exact permission-denied HandleError paired with read-denied-2.
            local_3_tmsgs = [m for m in client.snapshots[3].messages if isinstance(m, ToolMessage)]
            assert [m.tool_call_id for m in local_3_tmsgs] == ["read-ok-1", "read-denied-2"]
            err2 = json.loads(str(local_3_tmsgs[1].content))
            assert err2["code"] == "infra" and err2["subcode"] == "permission-denied"

            # Verify agent.finished has kind='infra' and Question C was opened with facts + subcode!
            ag_fin = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.finished")
            assert len(ag_fin) == 1
            assert ag_fin[0].payload["result"]["kind"] == "infra"

            snap_q = await mgr.get_snapshot(sid)
            assert snap_q.pending is not None and snap_q.pending.kind == "question"
            q_text = snapshot_questions(snap_q)[0]
            assert "24 %" in q_text and "permission-denied" in q_text
        finally:
            engine.dispose()

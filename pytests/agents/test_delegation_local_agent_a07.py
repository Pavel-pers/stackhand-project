"""Phase A-04 tests for A07 delegation, local agent reads, SSH precheck, parameter fixes & coverage.

Covers Check Rows from `docs/plans/A/A-04.md`:
- Row 1: Orientir (7 Dec «Когда вчера по Москве CPU сайта превышал 80 %?» — 4 model turns,
  1 handle execution, 18:10–18:20 МСК, 87 %, 94 %, source) AND variant «сейчас»
  (`host.now_resources({})` with `observed_at` over real local AsyncSSH + real H-P2 HandleExecutor).
- Row 2: Recent scheduled jobs without period -> `host.sched_jobs` receives 7-day window ending at
  original request time, period named in reply, zero clarifying questions.
- Row 3: Passport divergence (`api` on `v1` in passport, real `docker.now_containers` returns `v2`,
  second model input sees first result, same run calls real `docker.log_excerpt`, both pairs retain
  distinct `tool_call_id`s, answer cites both versions & actual source, `ServerRepository` unchanged).
- Row 4: Duplicate server names — missing/wrong IP rejected with 0 SSH checks, corrected IP queries
  ONLY selected host via real `before_delegate`, SSH private keys never leak into `ModelInput`,
  LangGraph checkpoints, or `JournalStore`.
- Row 10: Reversed window (`start > end`) -> real `validate_handle_arguments` returns `invalid-param`
  -> agent fixes bounds by `comment`/`example` preserving goal; both pairs keep distinct `tool_call_id`.
- Row 11: `no-data-for-period` (window + earliest entry without shift) vs full coverage with 0 peaks
  vs partial truncated summary (`warnings` gaps + `truncated=True`).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from pytests.handles._ssh_fixture import FixtureHost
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
    no_data,
)
from stackhand.inference import TurnRunner, make_scripted_tool_reply

from .helpers_a04 import (
    assert_no_secret_leak,
    configure_docker_fixture,
    configure_host_now_resources,
    get_real_qwen38_gate,
    make_fixed_host_context,
    make_fixture_connection_factory,
    make_i06_client,
    make_sqlite_env,
    run_work_prompt,
    seed_server_for_fixture_host,
    snapshot_messages,
    step_utc_clock,
)


async def test_row01_orientir_cpu_peaks_four_model_turns_one_handle_and_replay(
    tmp_path: Path,
) -> None:
    """Row 1 (Orientir): 7 Dec CPU > 80 % yesterday MSK -> 4 model turns, 1 handle execution, replay."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row01_orientir.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-web-01",
                session_id="sess-add-web-01",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Основной веб-сервер сайта",
                full_desc="Сервер web-01 обслуживает основной корпоративный сайт.",
                tags=("host", "web"),
                tags_short_desc={"host": "Linux-хост", "web": "nginx HTTPS"},
                tags_full_desc={"host": "Ubuntu 24.04, 8 vCPU, 16 ГБ RAM", "web": "nginx для site.example"},
            )

            recorded_handle_calls: list[tuple[str, dict[str, Any]]] = []

            async def type_a_hook(
                name: str,
                args: Arguments,
                reader: HostReader | None,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation | None:
                _ = (reader, ctx, timeout_s)
                dumped = args.model_dump(by_alias=True, mode="json")
                recorded_handle_calls.append((name, dumped))
                if name == "host.load_peaks":
                    return Observation(
                        data=[
                            {
                                "resource": "cpu",
                                "threshold_pct": 80,
                                "interval_start": "2026-12-06T18:10:00+03:00",
                                "interval_end": "2026-12-06T18:20:00+03:00",
                                "avg_pct": 87,
                                "peak_pct": 94,
                                "top_processes": ["php-fpm"],
                            }
                        ],
                        period=Window(
                            start="2026-12-06T00:00:00+03:00",
                            end="2026-12-07T00:00:00+03:00",
                        ),
                        warnings=[],
                        truncated=False,
                    )
                return None

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": (
                                "На web-01 выясните, когда за выбранные сутки загрузка CPU "
                                "превышала 80 % и до какого значения доходила. Границы интервала — "
                                "start=2026-12-06T00:00:00+03:00, end=2026-12-07T00:00:00+03:00."
                            ),
                        },
                        call_id="del-r1",
                        thinking="Выбираю web-01 и задаю вчерашние сутки по МСК.",
                    ),
                    make_scripted_tool_reply(
                        "host.load_peaks",
                        {
                            "resource": "cpu",
                            "threshold_pct": 80,
                            "window": {
                                "start": "2026-12-06T00:00:00+03:00",
                                "end": "2026-12-07T00:00:00+03:00",
                            },
                        },
                        call_id="h-peaks-1",
                        thinking="LOCAL-PRIVATE-THINKING-ORIENTIR",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "По журналу измерений процессора web-01 за сутки с 6 декабря 00:00 "
                                "до 7 декабря 00:00 МСК нагрузка превысила 80 % один раз, "
                                "с 18:10 до 18:20. В этом интервале средняя загрузка составила 87 %, "
                                "максимальная — 94 %."
                            )
                        },
                        call_id="ans-r1",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 по журналу измерений процессора за 6 декабря 2026 года "
                                "(с 00:00 до 00:00 МСК) загрузка CPU превышала 80 % один раз: "
                                "с 18:10 до 18:20 МСК, среднее значение 87 %, пик 94 %."
                            )
                        },
                        call_id="user-r1",
                    ),
                ],
                fixture_ref="row01-orientir",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                type_a_handler=type_a_hook,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Когда вчера по Москве CPU сайта превышал 80 %?")
            client.assert_complete()

            # Exactly 4 model turns: delegate, host.load_peaks, answer, answer-user
            assert len(client.snapshots) == 4
            # Exactly 1 handle execution with canonical arguments
            assert len(recorded_handle_calls) == 1
            h_name, h_args = recorded_handle_calls[0]
            assert h_name == "host.load_peaks"
            assert h_args == {
                "resource": "cpu",
                "threshold_pct": 80,
                "window": {
                    "start": "2026-12-06T00:00:00+03:00",
                    "end": "2026-12-07T00:00:00+03:00",
                },
            }

            # Real SSH before_delegate ran once with 0 sudo commands!
            assert len(host.auth_attempts) == 1
            assert host.commands == []
            assert host.write_operations == []

            # Final user reply contains exact interval, avg, peak, and plain-Russian source.
            snap = await mgr.get_snapshot(sid)
            assistant_msgs = snapshot_messages(snap, speaker="assistant")
            assert len(assistant_msgs) == 1
            reply_text = assistant_msgs[0]
            assert "18:10" in reply_text and "18:20" in reply_text
            assert "87 %" in reply_text and "94 %" in reply_text
            assert "журналу измерений процессора" in reply_text

            # Orchestrator's 2nd ModelInput must NOT contain raw local readings or thinking.
            orch_turn2_body = client.snapshots[3].prepared.body.decode("utf-8")
            assert "LOCAL-PRIVATE-THINKING-ORIENTIR" not in orch_turn2_body
            assert "php-fpm" not in orch_turn2_body

            # Journal correlation: agent.started, agent.finished, and exact replay lookup by (sid, run_id, call_id).
            ag_started = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")
            ag_finished = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.finished")
            assert len(ag_started) == 1
            assert len(ag_finished) == 1
            run_id = ag_started[0].run_id
            assert run_id is not None
            assert ag_started[0].parent_call_id == "del-r1"
            assert ag_started[0].server_id == "srv-web-01"
            assert ag_finished[0].run_id == run_id
            assert ag_finished[0].parent_call_id == "del-r1"

            replay = journal.extract_replay_tool_record(
                sid,
                run_id=run_id,
                call_id="h-peaks-1",
                expected_name="host.load_peaks",
                expected_args={
                    "resource": "cpu",
                    "threshold_pct": 80,
                    "window": {
                        "start": "2026-12-06T00:00:00+03:00",
                        "end": "2026-12-07T00:00:00+03:00",
                    },
                },
            )
            assert replay.outcome == "ok"
            assert replay.is_fixture is True
            assert replay.observation is not None
            assert replay.observation["data"][0]["avg_pct"] == 87
            assert replay.observation["data"][0]["peak_pct"] == 94
        finally:
            engine.dispose()


async def test_row01_now_resources_real_asyncssh_and_real_handle_executor(tmp_path: Path) -> None:
    """Row 1 (variant «сейчас»): real AsyncSSH + real H-P2 `host.now_resources({})` with `observed_at`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row01_now.sqlite")
    async with FixtureHost() as host:
        try:
            configure_host_now_resources(host, cpu_busy_ticks=24, cpu_total_ticks=100, top_process="worker")
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-now-01",
                session_id="sess-add-now",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер сайта",
                full_desc="Linux-сервер web-01.",
                tags=("host", "web"),
            )

            observed_dt = datetime(2026, 12, 7, 7, 0, 0, tzinfo=UTC)
            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": "Проверьте текущую загрузку CPU и активные процессы сейчас.",
                        },
                        call_id="del-now",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="read-now-1"),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-01 2026-12-07 в 07:00 UTC (10:00 МСК) разовая проверка "
                                "ресурсов показала загрузку CPU 24 %, ведущий процесс — worker."
                            )
                        },
                        call_id="ans-now",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 2026-12-07 в 07:00 UTC (10:00 МСК) разовая проверка "
                                "ресурсов показала загрузку CPU 24 %, ведущий процесс — worker."
                            )
                        },
                        call_id="user-now",
                    ),
                ],
                fixture_ref="row01-now-real-ssh",
            )
            clock = step_utc_clock(observed_dt)
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(observed_dt),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Что грузит CPU сайта сейчас?")
            client.assert_complete()

            # Verify REAL SSH read operations ran (1 before_delegate + 1 handle read, 0 sudo, 0 writes).
            assert len(host.auth_attempts) == 2
            assert not any("sudo" in cmd for cmd in host.commands)
            assert any("/usr/bin/ps" in cmd for cmd in host.commands)
            assert ("open", "/proc/stat") in host.sftp_ops
            assert ("open", "/proc/meminfo") in host.sftp_ops
            assert host.write_operations == []

            # Verify local agent's 2nd ModelInput received real `observed_at` and real `cpu_pct: 24.0`.
            local_turn2_msgs = client.snapshots[2].messages
            tool_msgs = [m for m in local_turn2_msgs if isinstance(m, ToolMessage)]
            assert len(tool_msgs) == 1
            assert tool_msgs[0].name == "host.now_resources"
            assert tool_msgs[0].tool_call_id == "read-now-1"
            obs_payload = json.loads(str(tool_msgs[0].content))
            assert obs_payload["observed_at"] == "2026-12-07T07:00:00Z"
            assert "period" not in obs_payload
            assert obs_payload["data"][0]["cpu_pct"] == 24.0
            assert obs_payload["data"][0]["top_process"] == "worker"

            # Verify U02 replay record has `is_fixture=False` (real H-P2 Type B execution!).
            ag_started = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")
            run_id = ag_started[0].run_id
            assert run_id is not None
            replay = journal.extract_replay_tool_record(
                sid,
                run_id=run_id,
                call_id="read-now-1",
                expected_name="host.now_resources",
                expected_args={},
            )
            assert replay.outcome == "ok"
            assert replay.is_fixture is False
            assert replay.observation is not None
            assert replay.observation["observed_at"] == "2026-12-07T07:00:00Z"
        finally:
            engine.dispose()


async def test_row02_sched_jobs_without_period_seven_day_window_no_clarify(tmp_path: Path) -> None:
    """Row 2: Omitted period for scheduled jobs -> `host.sched_jobs` uses 7 days before request, 0 ask-user."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row02_sched.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-sched",
                session_id="sess-add-sched",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер с cron-заданиями",
                full_desc="Сервер web-01 с регулярным ночным резервным копированием.",
                tags=("host",),
            )

            captured_windows: list[dict[str, str]] = []

            async def type_a_hook(
                name: str,
                args: Arguments,
                reader: HostReader | None,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation | None:
                _ = (reader, ctx, timeout_s)
                if name == "host.sched_jobs":
                    dumped = args.model_dump(by_alias=True, mode="json")
                    captured_windows.append(dumped["window"])
                    return Observation(
                        data=[
                            {
                                "job": "nightly-backup",
                                "schedule": "0 2 * * *",
                                "schedule_snapshot_at": "2026-12-07T08:00:00Z",
                                "runs": [
                                    {
                                        "started_at": "2026-12-07T02:00:00+03:00",
                                        "duration_s": 42,
                                        "exit_code": 0,
                                    }
                                ],
                            }
                        ],
                        period=Window(
                            start=dumped["window"]["start"],
                            end=dumped["window"]["end"],
                        ),
                        warnings=[],
                        truncated=False,
                    )
                return None

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": (
                                "Проверьте последние запуски заданий планировщика на web-01. "
                                "Период инженер не задал; момент исходного запроса — "
                                "2026-12-07T12:00:00+03:00. Примените окно ручки по умолчанию и "
                                "назовите фактический период."
                            ),
                        },
                        call_id="del-r2",
                    ),
                    make_scripted_tool_reply(
                        "host.sched_jobs",
                        {
                            "window": {
                                "start": "2026-11-30T12:00:00+03:00",
                                "end": "2026-12-07T12:00:00+03:00",
                            }
                        },
                        call_id="sched-r2",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-01 по журналу планировщика за последние 7 суток "
                                "(с 2026-11-30 12:00 до 2026-12-07 12:00 МСК) задание "
                                "nightly-backup успешно завершилось 2026-12-07 в 02:00 МСК (код 0, 42 с)."
                            )
                        },
                        call_id="ans-r2",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 по журналу планировщика за последние 7 суток "
                                "(с 30 ноября 2026 12:00 по 7 декабря 2026 12:00 МСК) "
                                "задание nightly-backup выполнилось успешно (код 0, 42 с)."
                            )
                        },
                        call_id="user-r2",
                    ),
                ],
                fixture_ref="row02-sched",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 9, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                type_a_handler=type_a_hook,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Как прошли последние запуски заданий на web-01?")
            client.assert_complete()

            # Verify exact 7-day window ending at original request time and 0 ask-user calls.
            assert captured_windows == [
                {
                    "start": "2026-11-30T12:00:00+03:00",
                    "end": "2026-12-07T12:00:00+03:00",
                }
            ]
            start_dt = datetime.fromisoformat(captured_windows[0]["start"])
            end_dt = datetime.fromisoformat(captured_windows[0]["end"])
            assert (end_dt - start_dt).days == 7

            tool_finished = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.finished")
            assert not any(ev.payload.get("name") == "ask-user" for ev in tool_finished)

            snap = await mgr.get_snapshot(sid)
            assert snap.pending is not None and snap.pending.kind == "prompt"
            assistant_msgs = snapshot_messages(snap, speaker="assistant")
            assert "7 суток" in assistant_msgs[0]
            assert "30 ноября 2026" in assistant_msgs[0]
        finally:
            engine.dispose()


async def test_row03_passport_divergence_real_docker_asyncssh_and_immutable_passport(
    tmp_path: Path,
) -> None:
    """Row 3: Passport has `api:v1`, real `docker.now_containers` -> `v2` -> `docker.log_excerpt`, passport unchanged."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row03_docker.sqlite")
    async with FixtureHost() as host:
        try:
            configure_docker_fixture(
                host,
                container_name="api",
                image="registry.local/api:v2",
                log_lines=(
                    "2026-12-07T09:15:00.000000000Z INFO startup image=v2",
                    "2026-12-07T09:30:12.000000000Z ERROR upstream timeout on /v2/orders",
                ),
            )
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-dock-01",
                session_id="sess-add-dock",
                server_id="srv-app-01",
                server_name="app-01",
                ip="192.0.2.20",
                short_desc="Сервер контейнеров API",
                full_desc="Сервер app-01: по паспорту контейнер api использует образ registry.local/api:v1.",
                tags=("host", "docker"),
                tags_short_desc={"host": "Linux-хост", "docker": "Контейнер api"},
                tags_full_desc={
                    "host": "Ubuntu 24.04",
                    "docker": "Контейнер api на образе registry.local/api:v1.",
                },
            )

            # Snapshot U01 server record BEFORE session.
            before_orch = repo.list_orchestrator_projections()
            before_local = repo.get_local_agent_projection("srv-app-01")
            before_pub = repo.get_server_public("srv-app-01")

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "app-01",
                            "prompt": (
                                "Проверьте актуальную версию образа контейнера api и "
                                "выведите выдержку ошибок из его журнала за окно "
                                "start=2026-12-07T09:00:00Z, end=2026-12-07T10:00:00Z."
                            ),
                        },
                        call_id="del-r3",
                    ),
                    make_scripted_tool_reply(
                        "docker.now_containers",
                        {},
                        call_id="dock-now-1",
                        thinking="Сначала проверю текущее состояние контейнеров Docker.",
                    ),
                    make_scripted_tool_reply(
                        "docker.log_excerpt",
                        {
                            "container": "api",
                            "filter": "ERROR",
                            "max_lines": 20,
                            "window": {
                                "start": "2026-12-07T09:00:00Z",
                                "end": "2026-12-07T10:00:00Z",
                            },
                        },
                        call_id="dock-log-2",
                        thinking="Фактический образ v2 (расходится с v1 в паспорте); читаю журнал api.",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На app-01 обнаружено расхождение с паспортом: в паспорте для "
                                "контейнера api указан образ registry.local/api:v1, однако по "
                                "текущему перечню контейнеров Docker на 2026-12-07 10:00 UTC "
                                "фактически запущен образ registry.local/api:v2. "
                                "В выдержке журнала контейнера api за 2026-12-07 09:00–10:00 UTC "
                                "найдена ошибка: upstream timeout on /v2/orders."
                            )
                        },
                        call_id="ans-r3",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На app-01 в паспорте для контейнера api указана версия v1, "
                                "но по текущему состоянию контейнеров Docker на 2026-12-07 10:00 UTC "
                                "работает образ registry.local/api:v2. В журнале контейнера api за "
                                "2026-12-07 09:00–10:00 UTC зафиксирована строка ERROR upstream timeout on /v2/orders."
                            )
                        },
                        call_id="user-r3",
                    ),
                ],
                fixture_ref="row03-docker-divergence",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_fixture_connection_factory({"192.0.2.20": host}),
                host_runtime_context_factory=make_fixed_host_context(
                    datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC)
                ),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Какая версия у контейнера api на app-01 и что в его журнале?")
            client.assert_complete()

            # 1. Verify local agent's 2nd input contains 1st docker.now_containers result with v2 & call_id.
            snap_local_2 = client.snapshots[2]
            tmsgs_2 = [m for m in snap_local_2.messages if isinstance(m, ToolMessage)]
            aimsgs_2 = [m for m in snap_local_2.messages if isinstance(m, AIMessage)]
            assert len(tmsgs_2) == 1 and len(aimsgs_2) == 1
            assert aimsgs_2[0].tool_calls[0]["id"] == "dock-now-1"
            assert tmsgs_2[0].tool_call_id == "dock-now-1"
            assert "registry.local/api:v2" in str(tmsgs_2[0].content)

            # 2. Verify local agent's 3rd input preserves BOTH pairs with distinct tool_call_ids!
            snap_local_3 = client.snapshots[3]
            tmsgs_3 = [m for m in snap_local_3.messages if isinstance(m, ToolMessage)]
            aimsgs_3 = [m for m in snap_local_3.messages if isinstance(m, AIMessage)]
            assert [m.tool_call_id for m in tmsgs_3] == ["dock-now-1", "dock-log-2"]
            assert [m.tool_calls[0]["id"] for m in aimsgs_3] == ["dock-now-1", "dock-log-2"]
            assert "upstream timeout on /v2/orders" in str(tmsgs_3[1].content)

            # 3. Both reads occurred in the SAME run_id and are replayable via U02!
            ag_started = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")
            assert len(ag_started) == 1
            run_id = ag_started[0].run_id
            assert run_id is not None

            rec1 = journal.extract_replay_tool_record(
                sid,
                run_id=run_id,
                call_id="dock-now-1",
                expected_name="docker.now_containers",
                expected_args={},
            )
            rec2 = journal.extract_replay_tool_record(
                sid,
                run_id=run_id,
                call_id="dock-log-2",
                expected_name="docker.log_excerpt",
                expected_args={
                    "container": "api",
                    "filter": "ERROR",
                    "max_lines": 20,
                    "window": {
                        "start": "2026-12-07T09:00:00Z",
                        "end": "2026-12-07T10:00:00Z",
                    },
                },
            )
            assert rec1.outcome == "ok" and rec1.is_fixture is False
            assert rec2.outcome == "ok" and rec2.is_fixture is False

            # 4. Verify reply cites BOTH v1 and v2 and actual source.
            snap = await mgr.get_snapshot(sid)
            assistant_msgs = snapshot_messages(snap, speaker="assistant")
            assert "v1" in assistant_msgs[0] and "v2" in assistant_msgs[0]
            assert "Docker" in assistant_msgs[0]

            # 5. Verify U01 ServerRepository record BEFORE and AFTER is 100% IDENTICAL!
            assert repo.list_orchestrator_projections() == before_orch
            assert repo.get_local_agent_projection("srv-app-01") == before_local
            assert repo.get_server_public("srv-app-01") == before_pub
        finally:
            engine.dispose()


async def test_row04_duplicate_names_ip_disambiguation_zero_ssh_before_fix_and_key_isolation(
    tmp_path: Path,
) -> None:
    """Row 4: Two same-named hosts; missing/wrong IP -> 0 SSH; fixed IP -> only target queried; 0 key leaks."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row04_dup_ip.sqlite")
    async with FixtureHost(allowed_user="ops1") as host1, FixtureHost(allowed_user="ops2") as host2:
        try:
            configure_host_now_resources(host1, cpu_busy_ticks=11, cpu_total_ticks=100, top_process="worker-1")
            configure_host_now_resources(host2, cpu_busy_ticks=63, cpu_total_ticks=100, top_process="worker-2")

            key1_pem = host1.user_key.export_private_key().decode("utf-8")
            key2_pem = host2.user_key.export_private_key().decode("utf-8")

            seed_server_for_fixture_host(
                repo,
                host1,
                operation_id="op-dup-1",
                session_id="sess-add-dup-1",
                server_id="srv-app-1",
                server_name="app",
                ip="192.0.2.11",
                short_desc="Первый сервер приложения",
                full_desc="FULL-HOST-ONE-ONLY",
                tags=("host",),
                override_ssh_key=key1_pem,
            )
            seed_server_for_fixture_host(
                repo,
                host2,
                operation_id="op-dup-2",
                session_id="sess-add-dup-2",
                server_id="srv-app-2",
                server_name="app",
                ip="192.0.2.12",
                short_desc="Второй сервер приложения",
                full_desc="FULL-HOST-TWO-ONLY",
                tags=("host",),
                override_ssh_key=key2_pem,
            )

            connected_targets: list[tuple[str, str]] = []
            client = make_i06_client(
                [
                    # Turn 1: missing IP header for duplicate name 'app' -> rejected pre-SSH!
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "app", "prompt": "Проверьте текущую загрузку CPU."},
                        call_id="del-bad-1",
                    ),
                    # Turn 2: wrong IP header for duplicate name 'app' -> rejected pre-SSH!
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "app", "prompt": "IP 192.0.2.99\nПроверьте текущую загрузку CPU."},
                        call_id="del-bad-2",
                    ),
                    # Turn 3: exact canonical IP of host2 -> admitted!
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "app", "prompt": "IP 192.0.2.12\nПроверьте текущую загрузку CPU."},
                        call_id="del-good-3",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="read-h2"),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На app (192.0.2.12) 2026-12-07 в 10:00 UTC разовая проверка "
                                "ресурсов показала CPU 63 %, ведущий процесс — worker-2."
                            )
                        },
                        call_id="ans-h2",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На сервере app (192.0.2.12) 2026-12-07 в 10:00 UTC разовая "
                                "проверка ресурсов показала загрузку CPU 63 % (процесс worker-2)."
                            )
                        },
                        call_id="user-h2",
                    ),
                ],
                fixture_ref="row04-dup-ip",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_fixture_connection_factory(
                    {"192.0.2.11": host1, "192.0.2.12": host2},
                    recorded_targets=connected_targets,
                ),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Проверь CPU на app 192.0.2.12 сейчас")
            client.assert_complete()

            # First 2 attempts rejected pre-SSH; ONLY host2 (srv-app-2, 192.0.2.12) ever touched!
            rejected = journal.list_events(scope_kind="session", scope_id=sid, kind="tool.rejected")
            assert len(rejected) == 2
            assert all(ev.payload["name"] == "delegate" for ev in rejected)

            assert host1.auth_attempts == []
            assert host1.sftp_ops == []
            assert host1.commands == []
            assert len(host2.auth_attempts) == 2  # 1 before_delegate + 1 host.now_resources
            assert connected_targets == [("srv-app-2", "192.0.2.12")]

            # Local agent received stripped prompt (no 'IP 192.0.2.12') and ONLY host2's full-desc!
            local_body = client.snapshots[3].prepared.body.decode("utf-8")
            assert "FULL-HOST-TWO-ONLY" in local_body
            assert "FULL-HOST-ONE-ONLY" not in local_body
            local_task_msg = str(client.snapshots[3].messages[1].content)
            assert "IP 192.0.2.12" not in local_task_msg
            assert "Проверьте текущую загрузку CPU." in local_task_msg

            # Verify SSH private key lines NEVER leaked anywhere!
            key1_body = next(ln for ln in key1_pem.splitlines() if ln and "PRIVATE KEY" not in ln)
            key2_body = next(ln for ln in key2_pem.splitlines() if ln and "PRIVATE KEY" not in ln)
            assert_no_secret_leak(
                [key1_body, key2_body, "BEGIN OPENSSH PRIVATE KEY"],
                snapshots=client.snapshots,
                journal=journal,
                session_id=sid,
                checkpointer=runner.checkpointer,
            )
        finally:
            engine.dispose()


async def test_row10_reversed_window_real_validate_handle_arguments_invalid_param_and_fix(
    tmp_path: Path,
) -> None:
    """Row 10: Reversed window (`start > end`) -> real `validate_handle_arguments` `invalid-param` -> fix."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row10_window.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-win",
                session_id="sess-add-win",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            hook_calls: list[dict[str, Any]] = []

            async def type_a_hook(
                name: str,
                args: Arguments,
                reader: HostReader | None,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Observation | None:
                _ = (reader, ctx, timeout_s)
                if name == "host.load_profile":
                    dumped = args.model_dump(by_alias=True, mode="json")
                    hook_calls.append(dumped)
                    return Observation(
                        data=[{"hour": "2026-12-06T18:00:00+03:00", "avg_pct": 52, "p95_pct": 78, "max_pct": 81}],
                        period=Window(
                            start=dumped["window"]["start"],
                            end=dumped["window"]["end"],
                        ),
                        warnings=[],
                        truncated=False,
                    )
                return None

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": (
                                "Постройте почасовой профиль CPU за 6 декабря МСК: "
                                "start=2026-12-06T00:00:00+03:00, end=2026-12-07T00:00:00+03:00."
                            ),
                        },
                        call_id="del-r10",
                    ),
                    # Reversed window: start > end -> caught by real validate_handle_arguments!
                    make_scripted_tool_reply(
                        "host.load_profile",
                        {
                            "resource": "cpu",
                            "step": "hour",
                            "window": {
                                "start": "2026-12-07T00:00:00+03:00",
                                "end": "2026-12-06T00:00:00+03:00",
                            },
                        },
                        call_id="prof-bad-1",
                    ),
                    # Fixed window preserving resource='cpu' and step='hour'
                    make_scripted_tool_reply(
                        "host.load_profile",
                        {
                            "resource": "cpu",
                            "step": "hour",
                            "window": {
                                "start": "2026-12-06T00:00:00+03:00",
                                "end": "2026-12-07T00:00:00+03:00",
                            },
                        },
                        call_id="prof-good-2",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "По журналу измерений CPU web-01 за 2026-12-06 00:00–2026-12-07 00:00 МСК "
                                "пиковый час 18:00–19:00 МСК: среднее 52 %, p95 78 %, максимум 81 %."
                            )
                        },
                        call_id="ans-r10",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 по журналу измерений CPU за 2026-12-06 00:00–2026-12-07 00:00 МСК "
                                "в час 18:00–19:00 МСК среднее составило 52 %, p95 78 %, максимум 81 %."
                            )
                        },
                        call_id="user-r10",
                    ),
                ],
                fixture_ref="row10-reversed-window",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                type_a_handler=type_a_hook,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Как менялась загрузка CPU web-01 вчера по часам?")
            client.assert_complete()

            # Hook was ONLY called once (reversed window caught BEFORE hook by real validate_handle_arguments!).
            assert len(hook_calls) == 1
            assert hook_calls[0]["window"] == {
                "start": "2026-12-06T00:00:00+03:00",
                "end": "2026-12-07T00:00:00+03:00",
            }

            # Local agent turn 2 received real invalid-param with comment & example paired with prof-bad-1.
            local_2_tmsgs = [m for m in client.snapshots[2].messages if isinstance(m, ToolMessage)]
            assert len(local_2_tmsgs) == 1
            assert local_2_tmsgs[0].tool_call_id == "prof-bad-1"
            err_obj = json.loads(str(local_2_tmsgs[0].content))
            assert err_obj["code"] == "invalid-param"
            assert err_obj["comment"] and err_obj["example"]
            assert "subcode" not in err_obj

            # Local agent turn 3 preserves BOTH pairs with their own tool_call_ids and read_remaining=18.
            local_3_tmsgs = [m for m in client.snapshots[3].messages if isinstance(m, ToolMessage)]
            assert [m.tool_call_id for m in local_3_tmsgs] == ["prof-bad-1", "prof-good-2"]
            assert '{"read":18}' in str(client.snapshots[3].messages[0].content)

            # Both tool.finished records exist under the same run_id in U02!
            run_id = journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started")[0].run_id
            assert run_id is not None
            bad_replay = journal.extract_replay_tool_record(
                sid,
                run_id=run_id,
                call_id="prof-bad-1",
                expected_name="host.load_profile",
                expected_args={
                    "resource": "cpu",
                    "step": "hour",
                    "window": {
                        "start": "2026-12-07T00:00:00+03:00",
                        "end": "2026-12-06T00:00:00+03:00",
                    },
                },
            )
            assert bad_replay.outcome == "error"
            assert bad_replay.error is not None and bad_replay.error["code"] == "invalid-param"
        finally:
            engine.dispose()


async def test_row11_no_data_vs_full_zero_peaks_vs_partial_truncated_summary(
    tmp_path: Path,
) -> None:
    """Row 11: `no-data-for-period` vs full coverage 0 peaks vs partial truncated summary."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row11_coverage.sqlite")
    async with FixtureHost() as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-cov",
                session_id="sess-add-cov",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер",
                full_desc="Сервер web-01.",
                tags=("host",),
            )

            mode = ["no_data"]

            async def type_a_hook(
                name: str,
                args: Arguments,
                reader: HostReader | None,
                ctx: HostRuntimeContext,
                timeout_s: float,
            ) -> Any:
                _ = (reader, ctx, timeout_s)
                if name != "host.load_peaks":
                    return None
                dumped = args.model_dump(by_alias=True, mode="json")
                win = Window(**dumped["window"])
                if mode[0] == "no_data":
                    return no_data(
                        win,
                        earliest="2026-12-08T00:00:00+03:00",
                    )
                if mode[0] == "full_zero":
                    return Observation(data=[], period=win, warnings=[], truncated=False)
                return Observation(
                    data=[
                        {
                            "resource": "cpu",
                            "threshold_pct": 80,
                            "interval_start": "2026-12-09T14:00:00+03:00",
                            "interval_end": "2026-12-09T14:10:00+03:00",
                            "avg_pct": 84,
                            "peak_pct": 89,
                        }
                    ],
                    period=win,
                    warnings=[
                        (
                            "Неполное покрытие: данные доступны только с 2026-12-09T12:00:00+03:00 "
                            "до 2026-12-10T00:00:00+03:00; пробел 00:00–12:00."
                        )
                    ],
                    truncated=True,
                )

            clock = step_utc_clock(datetime(2026, 12, 10, 9, 0, 0, tzinfo=UTC))

            # --- Case A: no-data-for-period (window + earliest entry without shifting window) ---
            mode[0] = "no_data"
            client_a = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": (
                                "Проверьте пики CPU > 80 % за 2026-12-06T00:00:00+03:00.."
                                "2026-12-07T00:00:00+03:00."
                            ),
                        },
                        call_id="del-11a",
                    ),
                    make_scripted_tool_reply(
                        "host.load_peaks",
                        {
                            "resource": "cpu",
                            "threshold_pct": 80,
                            "window": {
                                "start": "2026-12-06T00:00:00+03:00",
                                "end": "2026-12-07T00:00:00+03:00",
                            },
                        },
                        call_id="peaks-11a",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-01 за запрошенный период 2026-12-06 00:00–2026-12-07 00:00 МСК "
                                "данных о нагрузке нет; первые измерения относятся к 2026-12-08 00:00 МСК."
                            )
                        },
                        call_id="ans-11a",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "По web-01 за 6 декабря 2026 года (00:00–00:00 МСК) данных о нагрузке CPU "
                                "нет: самые ранние записи журнала начинаются с 8 декабря 2026 00:00 МСК."
                            )
                        },
                        call_id="user-11a",
                    ),
                ],
                fixture_ref="row11-no-data",
            )
            deps_a = WorkGraphDeps(
                turn_runner=TurnRunner(client_a, get_real_qwen38_gate(), utc_now=clock),
                type_a_handler=type_a_hook,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_a = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_a)),
            )
            sid_a = await run_work_prompt(mgr_a, "Были ли пики CPU > 80 % 6 декабря?", open_cmd="o-11a", prompt_cmd="p-11a")
            client_a.assert_complete()
            assert len(client_a.snapshots) == 4  # No window shift / no second read!
            local_tmsg_a = next(m for m in client_a.snapshots[2].messages if isinstance(m, ToolMessage))
            no_data_obj = json.loads(str(local_tmsg_a.content))
            assert no_data_obj["code"] == "no-data-for-period"
            assert "2026-12-08" in no_data_obj["comment"]
            reply_a = snapshot_messages(await mgr_a.get_snapshot(sid_a), speaker="assistant")[0]
            assert "6 декабря 2026" in reply_a and "8 декабря 2026" in reply_a
            assert "0 превышений" not in reply_a

            # --- Case B: full coverage with 0 peaks ---
            mode[0] = "full_zero"
            client_b = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": "Проверьте пики CPU > 80 % за 2026-12-08T00:00:00+03:00..2026-12-09T00:00:00+03:00.",
                        },
                        call_id="del-11b",
                    ),
                    make_scripted_tool_reply(
                        "host.load_peaks",
                        {
                            "resource": "cpu",
                            "threshold_pct": 80,
                            "window": {
                                "start": "2026-12-08T00:00:00+03:00",
                                "end": "2026-12-09T00:00:00+03:00",
                            },
                        },
                        call_id="peaks-11b",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "По журналу измерений процессора web-01 за полные сутки "
                                "2026-12-08 00:00–2026-12-09 00:00 МСК превышений 80 % не обнаружено (0)."
                            )
                        },
                        call_id="ans-11b",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 по полному журналу измерений процессора за 8 декабря 2026 "
                                "(00:00–00:00 МСК) превышений 80 % не обнаружено (0)."
                            )
                        },
                        call_id="user-11b",
                    ),
                ],
                fixture_ref="row11-full-zero",
            )
            deps_b = WorkGraphDeps(
                turn_runner=TurnRunner(client_b, get_real_qwen38_gate(), utc_now=clock),
                type_a_handler=type_a_hook,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_b = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_b)),
            )
            sid_b = await run_work_prompt(mgr_b, "Были ли пики CPU > 80 % 8 декабря?", open_cmd="o-11b", prompt_cmd="p-11b")
            client_b.assert_complete()
            obs_b = json.loads(
                str(next(m for m in client_b.snapshots[2].messages if isinstance(m, ToolMessage)).content)
            )
            assert obs_b["data"] == [] and obs_b["warnings"] == [] and obs_b["truncated"] is False
            reply_b = snapshot_messages(await mgr_b.get_snapshot(sid_b), speaker="assistant")[0]
            assert "превышений 80 % не обнаружено" in reply_b

            # --- Case C: partial coverage + truncated=True ---
            mode[0] = "partial_trunc"
            client_c = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "web-01",
                            "prompt": "Проверьте пики CPU > 80 % за 2026-12-09T00:00:00+03:00..2026-12-10T00:00:00+03:00.",
                        },
                        call_id="del-11c",
                    ),
                    make_scripted_tool_reply(
                        "host.load_peaks",
                        {
                            "resource": "cpu",
                            "threshold_pct": 80,
                            "window": {
                                "start": "2026-12-09T00:00:00+03:00",
                                "end": "2026-12-10T00:00:00+03:00",
                            },
                        },
                        call_id="peaks-11c",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-01 по журналу измерений процессора за 2026-12-09 00:00–2026-12-10 00:00 МСК "
                                "покрытие неполное (пробел 00:00–12:00 МСК), сводка усечена (truncated). "
                                "В покрытой части зафиксирован пик 14:00–14:10 МСК (среднее 84 %, пик 89 %)."
                            )
                        },
                        call_id="ans-11c",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 по журналу измерений процессора за 9 декабря 2026 (00:00–00:00 МСК) "
                                "покрытие неполное (пробел с 00:00 до 12:00 МСК) и выдача усечена. "
                                "В доступной части отмечен пик 14:00–14:10 МСК (среднее 84 %, пик 89 %)."
                            )
                        },
                        call_id="user-11c",
                    ),
                ],
                fixture_ref="row11-partial-trunc",
            )
            deps_c = WorkGraphDeps(
                turn_runner=TurnRunner(client_c, get_real_qwen38_gate(), utc_now=clock),
                type_a_handler=type_a_hook,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            mgr_c = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(work_graph=build_work_graph(deps_c)),
            )
            sid_c = await run_work_prompt(mgr_c, "Были ли пики CPU > 80 % 9 декабря?", open_cmd="o-11c", prompt_cmd="p-11c")
            client_c.assert_complete()

            obs_c = json.loads(
                str(next(m for m in client_c.snapshots[2].messages if isinstance(m, ToolMessage)).content)
            )
            assert obs_c["truncated"] is True
            assert len(obs_c["warnings"]) == 1 and "пробел 00:00–12:00" in obs_c["warnings"][0]
            reply_c = snapshot_messages(await mgr_c.get_snapshot(sid_c), speaker="assistant")[0]
            assert "пробел" in reply_c and "усечена" in reply_c
        finally:
            engine.dispose()

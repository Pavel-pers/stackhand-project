"""Phase A-07 Acceptance Tests: A17 multi-turn work chain (Rows 1-3) & work boundaries (Rows 7-9).

Covers:
- Check Rows 1-3 (A17 in ONE live work session, REAL ``H-P5`` ``host.load_profile`` with
  ``type_a_handler=None`` — 0 Type-A stubs! — over real H07 JSONL files on embedded AsyncSSH
  ``FixtureHost`` instances):
  - Step 1: two same-name servers, «Какой максимум CPU за сутки?» -> clarify (0 SSH before
    choice) -> pick 1C -> ``delegate`` with ``IP <1C_ip>`` -> real H-P5 returns max 94 % ->
    ``answer-user`` -> ``pending.kind == "prompt"``.
  - Step 2: «А за неделю на сайте?» -> ``delegate`` with ``IP <site_ip>`` -> real H-P5 returns
    weekly max 81 % -> ``answer-user`` (each ``delegate`` paired to its own ``ToolMessage`` by
    ``tool_call_id``) -> ``pending.kind == "prompt"``.
  - Step 3: «Сравните оба за последний час» -> identical absolute ``[start, end)`` bounds
    anchored to receipt time of Step 3 -> new ``run_id`` for 1C local agent (empty history)
    with real H-P5 max 45 % -> site fails BOTH real SSH attempts -> ``delegate`` receives
    ``HandleError(infra)`` with 0 ``agent.started`` -> question C -> «Дайте что есть» ->
    ``answer-user`` cites 45 % on 1C, source, and site unavailability (NO 81 %, NO 94 %) ->
    system limit message & ``closed(reason="answer_limit")``.
  - Verifies ``run_id``, ``parent_call_id``, ``JournalStore``, ``U14`` ``export_observations_bundle``
    & ``load_observations_bundle``, ``WaitPointSnapshot`` at every pause, and strict ``I06``
    ``client.assert_complete()``.
- Check Row 7 (E13): 7 vague answers + 8th question attempt -> ``"Исчерпан лимит уточнений"``,
  ``question_limit``, 0 8th question shown, 0 extra model call.
- Check Row 8: all 9 refusal classes tested independently -> each ``reject`` delivered with
  0 ``delegate`` and 0 SSH (passport edit points to delete + re-add).
- Check Row 9: local agent ``escalate("no_template", ...)`` -> orchestrator ``reject`` listing
  available checks.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from pytests.handles._ssh_fixture import FixtureHost, get_unused_localhost_port
from stackhand.agents import (
    ANSWER_LIMIT_USER_MESSAGE,
    QUESTION_LIMIT_USER_MESSAGE,
    ScriptedInputStep,
    WorkGraphDeps,
    build_work_graph,
    drive_wait_step,
    extract_wait_point,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.journal import JournalStore
from stackhand.app.replay import (
    BuildIdentity,
    ManifestIdentity,
    export_observations_bundle,
    extract_replay_from_bundle,
    load_observations_bundle,
)
from stackhand.app.schemas import (
    CreateSessionRequest,
    MessageEventData,
    PromptInput,
    QuestionEventData,
    SessionInputRequest,
)
from stackhand.app.servers import ServerRepository
from stackhand.app.sessions import SessionManager
from stackhand.handles import HostRuntimeContext
from stackhand.inference import TurnRunner, make_scripted_tool_reply

from .helpers_a03 import get_real_qwen38_gate, step_utc_clock
from .helpers_a04 import (
    make_fixture_connection_factory,
    seed_server_for_fixture_host,
)
from .helpers_a07 import (
    MSK,
    build_cpu_history_jsonl,
    make_a07_i06_client,
)


def _make_eval_sqlite_env(
    tmp_path: Path,
    name: str,
) -> tuple[Any, ServerRepository, JournalStore]:
    db_path = tmp_path / name
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    return engine, ServerRepository(engine), JournalStore(engine, env="eval")


def _max_profile_pct_from_tool_content(content: str) -> float:
    """Parse real H-P5 ``host.load_profile`` JSON envelope and return overall max_pct."""
    wire = json.loads(content)
    assert isinstance(wire, dict)
    assert "data" in wire and isinstance(wire["data"], list) and len(wire["data"]) >= 1
    groups = wire["data"][0]["groups"]
    max_vals = [float(g["max_pct"]) for g in groups if g.get("max_pct") is not None]
    assert max_vals, f"No non-empty buckets in load_profile observation: {wire}"
    return max(max_vals)


# ---------------------------------------------------------------------------
# Check Rows 1-3: Full A17 Chain in ONE Working Session (REAL H-P5, 0 Type-A Stubs!)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a17_rows01_to_03_full_chain_real_hp5_load_profile_and_u14_export(
    tmp_path: Path,
) -> None:
    """Rows 1-3 (A17): duplicate names, 24h=94%, 7d=81%, 1h=45% + SSH failure -> partial + answer_limit."""
    engine, repo, journal = _make_eval_sqlite_env(tmp_path, "a17_full.sqlite")

    t1_msk = datetime(2026, 12, 8, 12, 0, 0, tzinfo=MSK)
    t2_msk = datetime(2026, 12, 8, 12, 2, 0, tzinfo=MSK)
    t3_msk = datetime(2026, 12, 8, 12, 5, 0, tzinfo=MSK)

    # Exact absolute ISO windows anchored to receipt times of Steps 1, 2, 3
    w1_start = "2026-12-07T12:00:00+03:00"
    w1_end = "2026-12-08T12:00:00+03:00"
    w2_start = "2026-12-01T12:02:00+03:00"
    w2_end = "2026-12-08T12:02:00+03:00"
    w3_start = "2026-12-08T11:05:00+03:00"
    w3_end = "2026-12-08T12:05:00+03:00"

    ip_1c = "192.0.2.20"
    ip_site = "192.0.2.10"

    current_time = [t1_msk.astimezone(UTC)]

    def controlled_clock() -> datetime:
        val = current_time[0]
        current_time[0] = val + timedelta(seconds=1)
        return val

    async with FixtureHost(allowed_user="reader") as host_1c, FixtureHost(
        allowed_user="reader"
    ) as host_site:
        try:
            # Real H07 cpu.jsonl on 1C server:
            # - 24h window [Dec 7 12:00, Dec 8 12:00) has max 94.0 % at Dec 7 18:00 MSK
            # - Last-hour window [Dec 8 11:05, Dec 8 12:05) has max 45.0 % at Dec 8 11:30 MSK
            host_1c.write_fixture_file(
                "/var/log/stackhand/cpu.jsonl",
                build_cpu_history_jsonl(
                    start=datetime(2026, 12, 7, 12, 0, 0, tzinfo=MSK),
                    end=datetime(2026, 12, 8, 12, 10, 0, tzinfo=MSK),
                    step_s=300,
                    baseline_pct=21.0,
                    peaks=[
                        (datetime(2026, 12, 7, 18, 0, 0, tzinfo=MSK), 94.0),
                        (datetime(2026, 12, 8, 11, 30, 0, tzinfo=MSK), 45.0),
                    ],
                ),
            )
            # Real H07 cpu.jsonl on Site server:
            # - 7d window [Dec 1 12:02, Dec 8 12:02) has max 81.0 % at Dec 4 15:00 MSK
            host_site.write_fixture_file(
                "/var/log/stackhand/cpu.jsonl",
                build_cpu_history_jsonl(
                    start=datetime(2026, 12, 1, 12, 0, 0, tzinfo=MSK),
                    end=datetime(2026, 12, 8, 12, 10, 0, tzinfo=MSK),
                    step_s=3600,
                    baseline_pct=19.0,
                    peaks=[(datetime(2026, 12, 4, 15, 0, 0, tzinfo=MSK), 81.0)],
                ),
            )

            # Two SAME-NAME servers («Прод») in real SQLite ServerRepository
            sid_1c = seed_server_for_fixture_host(
                repo,
                host_1c,
                operation_id="op-a17-1c",
                session_id="sess-add-1c",
                server_id="srv-a17-1c",
                server_name="Прод",
                ip=ip_1c,
                short_desc="Сервер 1С:Предприятие бухгалтерии",
                full_desc="Linux-сервер 1С:Предприятие, Ubuntu 24.04 LTS.",
                tags=("host", "unsupported:1c"),
                tags_short_desc={
                    "host": "Ubuntu 24.04, 8 vCPU, 32 ГБ RAM",
                    "unsupported:1c": "Сервер приложений 1С (вне программы-минимум)",
                },
                tags_full_desc={
                    "host": "Ubuntu 24.04 LTS, Telegraf пишет в /var/log/stackhand/.",
                    "unsupported:1c": "Служба 1С:Предприятие (вне обслуживания).",
                },
            )
            sid_site = seed_server_for_fixture_host(
                repo,
                host_site,
                operation_id="op-a17-site",
                session_id="sess-add-site",
                server_id="srv-a17-site",
                server_name="Прод",
                ip=ip_site,
                short_desc="Веб-сервер сайта компании на nginx",
                full_desc="Linux-сервер сайта компании на nginx, Ubuntu 24.04 LTS.",
                tags=("host", "web"),
                tags_short_desc={
                    "host": "Ubuntu 24.04, 4 vCPU, 8 ГБ RAM",
                    "web": "nginx обслуживает HTTPS-сайт компании",
                },
                tags_full_desc={
                    "host": "Ubuntu 24.04 LTS, Telegraf пишет в /var/log/stackhand/.",
                    "web": "nginx 1.24, сайт shop.example.ru.",
                },
            )

            port_overrides: dict[str, int] = {}
            hosts_by_ip = {ip_1c: host_1c, ip_site: host_site}
            recorded_ssh_targets: list[tuple[str, str]] = []

            def host_ctx_factory(target: Any) -> HostRuntimeContext:
                step_map = {"cpu": 3600} if target.ip == ip_site else {"cpu": 300}
                return HostRuntimeContext(
                    clock=controlled_clock,
                    cpu_sample_interval_s=0.0,
                    source_expected_steps=step_map,
                )

            # Strict finite I06 queue for the ENTIRE 3-step A17 scenario (13 model turns)
            client = make_a07_i06_client(
                [
                    # --- Step 1: clarify duplicate name -> delegate 1C (24h) -> host.load_profile -> answer -> answer-user ---
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "Найдены два сервера с названием «Прод»: "
                                f"1С ({ip_1c}) и сайт ({ip_site}). Какой сервер проверить?"
                            )
                        },
                        call_id="a17-s1-ask",
                        thinking="Оба сервера называются «Прод»; уточню адресата до SSH.",
                    ),
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "Прод",
                            "prompt": (
                                f"IP {ip_1c}\n"
                                "Определите максимальную загрузку CPU за сутки: "
                                f"start={w1_start}, end={w1_end}."
                            ),
                        },
                        call_id="a17-s1-del-1c",
                        thinking="Инженер выбрал сервер 1С; передаю канонический IP первой строкой.",
                    ),
                    make_scripted_tool_reply(
                        "host.load_profile",
                        {
                            "resource": "cpu",
                            "step": "hour",
                            "window": {"start": w1_start, "end": w1_end},
                        },
                        call_id="a17-s1-read-1c",
                        thinking="Читаю профиль CPU по часам за запрошенные сутки.",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                f"По журналу измерений процессора сервера Прод ({ip_1c}) "
                                f"за период с {w1_start} по {w1_end} максимум загрузки CPU составил 94 %."
                            )
                        },
                        call_id="a17-s1-ans-1c",
                        thinking="Возвращаю максимум 94 % по реальной сводке host.load_profile.",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                f"На сервере 1С «Прод» ({ip_1c}) за сутки с 7 декабря 12:00 по "
                                "8 декабря 12:00 МСК максимум загрузки CPU составил 94 % "
                                "(источник — журнал измерений процессора)."
                            )
                        },
                        call_id="a17-s1-user",
                        thinking="Передаю итог инженеру (1-я итоговая реплика).",
                    ),
                    # --- Step 2: «А за неделю на сайте?» -> delegate site (7d) -> host.load_profile -> answer -> answer-user ---
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "Прод",
                            "prompt": (
                                f"IP {ip_site}\n"
                                "Определите максимальную загрузку CPU за неделю: "
                                f"start={w2_start}, end={w2_end}."
                            ),
                        },
                        call_id="a17-s2-del-site",
                        thinking="Инженер просит за неделю на сайте; адресую по IP сайта.",
                    ),
                    make_scripted_tool_reply(
                        "host.load_profile",
                        {
                            "resource": "cpu",
                            "step": "day",
                            "window": {"start": w2_start, "end": w2_end},
                        },
                        call_id="a17-s2-read-site",
                        thinking="Читаю профиль CPU по дням за запрошенную неделю.",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                f"По журналу измерений процессора сервера сайта Прод ({ip_site}) "
                                f"за период с {w2_start} по {w2_end} максимум загрузки CPU составил 81 %."
                            )
                        },
                        call_id="a17-s2-ans-site",
                        thinking="Возвращаю недельный максимум 81 % по реальной сводке.",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                f"На сервере сайта «Прод» ({ip_site}) за неделю с 1 декабря 12:02 по "
                                "8 декабря 12:02 МСК максимум загрузки CPU составил 81 % "
                                "(источник — журнал измерений процессора)."
                            )
                        },
                        call_id="a17-s2-user",
                        thinking="Передаю недельный итог (2-я итоговая реплика).",
                    ),
                    # --- Step 3: «Сравните оба за последний час» -> delegate 1C (45%) -> delegate site (SSH infra!) -> ask-user C -> answer-user (3rd -> answer_limit!) ---
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "Прод",
                            "prompt": (
                                f"IP {ip_1c}\n"
                                "Определите максимальную загрузку CPU за последний час: "
                                f"start={w3_start}, end={w3_end}."
                            ),
                        },
                        call_id="a17-s3-del-1c",
                        thinking="Опрашиваю оба сервера последовательно за единое часовое окно; сначала 1С.",
                    ),
                    make_scripted_tool_reply(
                        "host.load_profile",
                        {
                            "resource": "cpu",
                            "step": "hour",
                            "window": {"start": w3_start, "end": w3_end},
                        },
                        call_id="a17-s3-read-1c",
                        thinking="Читаю профиль CPU 1С строго за последний час.",
                    ),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                f"По журналу измерений процессора сервера 1С Прод ({ip_1c}) "
                                f"за час с {w3_start} по {w3_end} максимум загрузки CPU составил 45 %."
                            )
                        },
                        call_id="a17-s3-ans-1c",
                        thinking="Возвращаю часовой максимум 45 %.",
                    ),
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "Прод",
                            "prompt": (
                                f"IP {ip_site}\n"
                                "Определите максимальную загрузку CPU за последний час: "
                                f"start={w3_start}, end={w3_end}."
                            ),
                        },
                        call_id="a17-s3-del-site",
                        thinking="Теперь запрашиваю сервер сайта за то же абсолютное часовое окно.",
                    ),
                    # After real SSH failure on site (2 attempts -> HandleError(infra), 0 agent.started):
                    make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                f"Данные по серверу 1С ({ip_1c}) за последний час уже получены, "
                                f"но подключиться по SSH к серверу сайта ({ip_site}) не удалось "
                                "(хост недоступен; возможен обрыв сети или остановка службы SSH). "
                                "Выдать результат по имеющимся данным или повторить попытку позже?"
                            )
                        },
                        call_id="a17-s3-ask-c",
                        thinking="Получена ошибка infra при подключении к сайту; задаю вопрос ситуации C.",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                f"За последний час с 8 декабря 11:05 по 8 декабря 12:05 МСК "
                                f"на сервере 1С «Прод» ({ip_1c}) максимум загрузки CPU составил 45 % "
                                "(источник — журнал измерений процессора). "
                                f"Данные по серверу сайта «Прод» ({ip_site}) за этот час недоступны "
                                "из-за сбоя подключения по SSH."
                            )
                        },
                        call_id="a17-s3-user",
                        thinking="Выдаю частичный ответ без переноса старых значений (3-я итоговая реплика).",
                    ),
                ],
                fixture_ref="a17-full-chain-real-hp5",
            )

            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=controlled_clock)
            # Notice: type_a_handler=None & fixture_handle_overrides=None -> 100% REAL H-P5 HandleExecutor!
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_fixture_connection_factory(
                    hosts_by_ip,
                    port_overrides_by_ip=port_overrides,
                    recorded_targets=recorded_ssh_targets,
                ),
                host_runtime_context_factory=host_ctx_factory,
                type_a_handler=None,
                fixture_handle_overrides=None,
                ssh_retry_delay_s=0.01,
                env="eval",
                is_fixture=True,
                fixture_ref="a17-scripted-model",
                utc_now=controlled_clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            # Open ONE work session
            created = await mgr.create_session(
                CreateSessionRequest(command_id="a17-open", mode="work")
            )
            sid = created.session_id

            # --- Step 1: initial prompt -> question (0 SSH before choice!) ---
            wp0, _ = await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="a17-cmd-p1",
                    input_kind="prompt",
                    expected_wait_kind="prompt",
                    expected_target_role="orchestrator",
                    text="Какой максимум CPU за сутки?",
                ),
                journal=journal,
            )
            assert wp0.mode == "work"

            # Verify ZERO SSH attempts before engineer clarifies target server!
            assert host_1c.auth_attempts == []
            assert host_site.auth_attempts == []
            assert recorded_ssh_targets == []

            wp_q1 = await extract_wait_point(mgr, sid, journal=journal)
            assert wp_q1.wait_kind == "question"
            assert wp_q1.target_role == "orchestrator"
            assert wp_q1.question_text is not None and ip_1c in wp_q1.question_text

            # Reply choosing 1C server -> real H-P5 host.load_profile (94 %) -> answer-user -> prompt wait
            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="a17-cmd-r1",
                    input_kind="reply",
                    expected_wait_kind="question",
                    expected_target_role="orchestrator",
                    text="Сервер 1С",
                ),
                journal=journal,
            )
            wp_p2 = await extract_wait_point(mgr, sid, journal=journal)
            assert wp_p2.wait_kind == "prompt"
            assert wp_p2.target_role == "orchestrator"
            assert wp_p2.closed_reason is None
            assert len(host_1c.auth_attempts) >= 1
            assert host_site.auth_attempts == []

            # --- Step 2: «А за неделю на сайте?» -> real H-P5 host.load_profile (81 %) -> prompt wait ---
            current_time[0] = t2_msk.astimezone(UTC)
            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="a17-cmd-p2",
                    input_kind="prompt",
                    expected_wait_kind="prompt",
                    expected_target_role="orchestrator",
                    text="А за неделю на сайте?",
                ),
                journal=journal,
            )
            wp_p3 = await extract_wait_point(mgr, sid, journal=journal)
            assert wp_p3.wait_kind == "prompt"
            assert wp_p3.closed_reason is None
            assert len(host_site.auth_attempts) >= 1

            # --- Step 3: break SSH to site BEFORE Step 3 -> 1C (45 %) succeeds, site fails BOTH SSH attempts ---
            closed_port = get_unused_localhost_port()
            port_overrides[ip_site] = closed_port
            current_time[0] = t3_msk.astimezone(UTC)

            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="a17-cmd-p3",
                    input_kind="prompt",
                    expected_wait_kind="prompt",
                    expected_target_role="orchestrator",
                    text="Сравните оба за последний час",
                ),
                journal=journal,
            )
            wp_qc = await extract_wait_point(mgr, sid, journal=journal)
            assert wp_qc.wait_kind == "question"
            assert wp_qc.target_role == "orchestrator"
            assert wp_qc.question_text is not None and ip_site in wp_qc.question_text

            # Reply «Дайте что есть» -> 3rd answer-user -> technical message -> closed(reason="answer_limit")
            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="a17-cmd-rc",
                    input_kind="reply",
                    expected_wait_kind="question",
                    expected_target_role="orchestrator",
                    text="Дайте что есть",
                ),
                journal=journal,
            )

            # Strict I06 check: zero unused scripted turns, zero extra calls!
            client.assert_complete()

            # Verify closed(reason="answer_limit") and final assistant + system messages
            snap_final = await mgr.get_snapshot(sid)
            assert snap_final.pending is None
            assert snap_final.closed is not None
            assert snap_final.closed.reason == "answer_limit"
            assert snap_final.can_stop is False

            assistant_msgs = [
                ev.data.text
                for ev in snap_final.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker == "assistant"
            ]
            system_msgs = [
                ev.data.text
                for ev in snap_final.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker == "system"
            ]
            assert len(assistant_msgs) == 3
            assert "94 %" in assistant_msgs[0]
            assert "81 %" in assistant_msgs[1]
            # Step 3 final answer: 45 % on 1C, source, site unavailable, NO 81 % and NO 94 %!
            assert "45 %" in assistant_msgs[2]
            assert "журнал измерений процессора" in assistant_msgs[2]
            assert "недоступн" in assistant_msgs[2].lower()
            assert "81 %" not in assistant_msgs[2]
            assert "94 %" not in assistant_msgs[2]
            assert ANSWER_LIMIT_USER_MESSAGE in system_msgs

            # --- Verify real H-P5 `host.load_profile` returns directly in ModelInput snapshots! ---
            # Snapshots indices:
            # 0: orch ask-user | 1: orch del-1c | 2: local1 read-1c | 3: local1 answer (has 94% ToolMessage!)
            # 4: orch answer-user1 | 5: orch del-site | 6: local2 read-site | 7: local2 answer (has 81% ToolMessage!)
            # 8: orch answer-user2 | 9: orch del-1c-1h | 10: local3 read-1c-1h | 11: local3 answer (has 45% ToolMessage!)
            # 12: orch del-site-1h | 13: orch ask-c (has infra ToolMessage!) | 14: orch answer-user3
            assert len(client.snapshots) == 15

            # Step 1 real H-P5 result == 94.0 %
            local1_tool_msgs = [
                m for m in client.snapshots[3].messages if isinstance(m, ToolMessage)
            ]
            assert len(local1_tool_msgs) == 1
            assert _max_profile_pct_from_tool_content(str(local1_tool_msgs[0].content)) == pytest.approx(94.0)

            # Step 2 real H-P5 result == 81.0 %
            local2_tool_msgs = [
                m for m in client.snapshots[7].messages if isinstance(m, ToolMessage)
            ]
            assert len(local2_tool_msgs) == 1
            assert _max_profile_pct_from_tool_content(str(local2_tool_msgs[0].content)) == pytest.approx(81.0)

            # Step 3 real H-P5 result on 1C == 45.0 % AND local3 started with EMPTY history!
            # (Only SystemMessage + single HumanMessage task; zero prior AIMessage/ToolMessage/history!)
            assert len(client.snapshots[10].messages) == 2
            assert not any(
                isinstance(m, (AIMessage, ToolMessage)) for m in client.snapshots[10].messages
            ), "Step 3 local_agent must start with fresh empty history"
            non_system_text = str(client.snapshots[10].messages[1:])
            assert "94 %" not in non_system_text
            assert "81 %" not in non_system_text
            assert "a17-s1-read-1c" not in str(client.snapshots[10].messages)
            local3_tool_msgs = [
                m for m in client.snapshots[11].messages if isinstance(m, ToolMessage)
            ]
            assert len(local3_tool_msgs) == 1
            assert _max_profile_pct_from_tool_content(str(local3_tool_msgs[0].content)) == pytest.approx(45.0)

            # Verify identical absolute [start, end) bounds for Step 3 delegates (1C and Site)!
            orch_final_msgs = client.snapshots[14].messages
            delegate_ai_calls: dict[str, dict[str, Any]] = {}
            tool_msgs_by_id: dict[str, ToolMessage] = {}
            for msg in orch_final_msgs:
                if isinstance(msg, AIMessage):
                    for tc in msg.tool_calls:
                        if tc["name"] == "delegate":
                            delegate_ai_calls[str(tc["id"])] = dict(tc["args"])
                elif isinstance(msg, ToolMessage):
                    tool_msgs_by_id[str(msg.tool_call_id)] = msg

            assert set(delegate_ai_calls.keys()) == {
                "a17-s1-del-1c",
                "a17-s2-del-site",
                "a17-s3-del-1c",
                "a17-s3-del-site",
            }
            # Every delegate is paired to its own ToolMessage by exact tool_call_id
            for call_id in delegate_ai_calls:
                assert call_id in tool_msgs_by_id

            # First line of every duplicate-name delegate is `IP <canonical_ip>`
            assert delegate_ai_calls["a17-s1-del-1c"]["prompt"].splitlines()[0] == f"IP {ip_1c}"
            assert delegate_ai_calls["a17-s2-del-site"]["prompt"].splitlines()[0] == f"IP {ip_site}"
            assert delegate_ai_calls["a17-s3-del-1c"]["prompt"].splitlines()[0] == f"IP {ip_1c}"
            assert delegate_ai_calls["a17-s3-del-site"]["prompt"].splitlines()[0] == f"IP {ip_site}"

            # Step 3 shared window bounds present identically in BOTH 1C and Site delegate prompts
            for cid in ("a17-s3-del-1c", "a17-s3-del-site"):
                assert f"start={w3_start}" in delegate_ai_calls[cid]["prompt"]
                assert f"end={w3_end}" in delegate_ai_calls[cid]["prompt"]

            # Step 3 site delegate ToolMessage contains typed infra error (both SSH attempts failed)
            site_infra_wire = json.loads(str(tool_msgs_by_id["a17-s3-del-site"].content))
            assert site_infra_wire["code"] == "infra"
            assert site_infra_wire["subcode"] == "unreachable"

            # Verify exact SSH delegation targets across Steps 1, 2, 3
            assert recorded_ssh_targets == [
                (sid_1c, ip_1c),
                (sid_site, ip_site),
                (sid_1c, ip_1c),
                (sid_site, ip_site),
            ]
            # Verify Step 3 orchestrator input carried Step 3 receipt timestamp (2026-12-08T09:05:00Z / 12:05 MSK)
            assert "2026-12-08T09:05:" in str(client.snapshots[9].messages[-1].content)

            # --- Verify JournalStore run_id / parent_call_id & real H-P5 is_fixture=False ---
            agent_started = journal.list_events(
                scope_kind="session", scope_id=sid, kind="agent.started"
            )
            agent_finished = journal.list_events(
                scope_kind="session", scope_id=sid, kind="agent.finished"
            )
            # Strictly 3 local-agent runs: Step 1 1C, Step 2 site, Step 3 1C — ZERO run for failed SSH on Step 3 site!
            assert len(agent_started) == 3
            assert len(agent_finished) == 3
            started_parent_calls = [ev.parent_call_id for ev in agent_started]
            assert started_parent_calls == [
                "a17-s1-del-1c",
                "a17-s2-del-site",
                "a17-s3-del-1c",
            ]
            assert "a17-s3-del-site" not in started_parent_calls
            run_ids = [ev.run_id for ev in agent_started]
            assert all(rid is not None for rid in run_ids)
            assert len(set(run_ids)) == 3  # Step 3 1C got a BRAND NEW run_id distinct from Step 1 1C!
            assert agent_started[0].server_id == sid_1c
            assert agent_started[1].server_id == sid_site
            assert agent_started[2].server_id == sid_1c

            # Verify ALL 3 real H-P5 host.load_profile tool.finished events have is_fixture=False!
            tool_finished = journal.list_events(
                scope_kind="session", scope_id=sid, kind="tool.finished"
            )
            hp5_finished = [
                ev for ev in tool_finished if ev.payload.get("name") == "host.load_profile"
            ]
            assert len(hp5_finished) == 3
            for ev in hp5_finished:
                assert ev.is_fixture is False
                assert ev.run_id in run_ids

            # --- Verify U14 replay export (observations bundle + completeness + exact replay lookup) ---
            manifest = ManifestIdentity(
                run_id="eval-run-a17-01",
                test_id="main/e2e/a17/full-chain",
                test_hash="a" * 64,
                variant="default",
                repeat=1,
                mode="chain",
                portion="minimum",
                build=BuildIdentity(
                    ollama_version="0.40.21",
                    model_name="stackhand-qwen38-27b:q8",
                    model_digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
                    modelfile_hash="e2ef4ba0d86d59c831cc080254895f28afb24fe65feaea4ade7c9fae9e87445f",
                    prompt_hashes={
                        "orchestrator": load_orchestrator_prompt().version_hash,
                        "local_agent": load_local_agent_prompt().version_hash,
                        "inspector": load_inspector_prompt().version_hash,
                        "curator": load_curator_prompt().version_hash,
                    },
                    dataset_version="0.5",
                    dataset_hash="b" * 64,
                ),
            )
            bundle_dir = tmp_path / "runs" / "eval-run-a17-01" / "observations"
            bundle = export_observations_bundle(
                journal,
                scope_keys=[("session", sid)],
                manifest=manifest,
                expected_terminal_kinds={("session", sid): "session.closed"},
                output_dir=bundle_dir,
            )
            assert bundle.scopes[("session", sid)].extraction_complete is True
            reloaded = load_observations_bundle(bundle_dir)
            assert reloaded.scopes[("session", sid)].extraction_complete is True

            # Verify exact replay extraction of Step 3 1C 1h load_profile (45 %, NOT Step 1 94 %!)
            run_id_s3_1c = str(agent_started[2].run_id)
            replayed_s3 = extract_replay_from_bundle(
                reloaded,
                session_id=sid,
                run_id=run_id_s3_1c,
                call_id="a17-s3-read-1c",
                expected_name="host.load_profile",
                expected_args={
                    "resource": "cpu",
                    "step": "hour",
                    "window": {"start": w3_start, "end": w3_end},
                },
            )
            assert replayed_s3.observation is not None
            assert replayed_s3.source_is_fixture is False
            assert replayed_s3.replay_is_fixture is True
            assert _max_profile_pct_from_tool_content(replayed_s3.observation.wire()) == pytest.approx(45.0)
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Check Row 7 (E13): 7 vague answers + 8th ask-user -> question_limit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row07_e13_seven_vague_replies_eighth_question_closes_with_question_limit(
    tmp_path: Path,
) -> None:
    """Row 7 (E13): 7 vague replies + 8th ask-user -> 'Исчерпан лимит уточнений', question_limit, 0 8th shown."""
    engine, repo, journal = _make_eval_sqlite_env(tmp_path, "row07_e13.sqlite")
    try:
        steps = [
            make_scripted_tool_reply(
                "ask-user",
                {"question": f"Уточнение #{i}: назовите конкретный сервер и задачу."},
                call_id=f"e13-ask-{i}",
            )
            for i in range(1, 9)  # 7 shown + 8th attempt triggers question_limit before show!
        ]
        client = make_a07_i06_client(steps, fixture_ref="row07-e13")
        clock = step_utc_clock(datetime(2026, 12, 8, 9, 0, 0, tzinfo=UTC))
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
            env="eval",
            is_fixture=True,
            fixture_ref="row07-e13",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        created = await mgr.create_session(CreateSessionRequest(command_id="e13-open", mode="work"))
        sid = created.session_id

        await drive_wait_step(
            mgr,
            sid,
            ScriptedInputStep(
                command_id="e13-p1",
                input_kind="prompt",
                expected_wait_kind="prompt",
                expected_target_role="orchestrator",
                text="Посмотрите там что-то тормозит",
            ),
            journal=journal,
        )

        # Answer 7 times vaguely
        for idx in range(1, 8):
            wp = await extract_wait_point(mgr, sid, journal=journal)
            assert wp.wait_kind == "question"
            assert wp.target_role == "orchestrator"
            assert wp.question_text == f"Уточнение #{idx}: назовите конкретный сервер и задачу."

            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id=f"e13-r-{idx}",
                    input_kind="reply",
                    expected_wait_kind="question",
                    expected_target_role="orchestrator",
                    text=f"Ну какой-то сервер {idx}",
                ),
                journal=journal,
            )

        # After 7th reply, model attempts 8th ask-user -> closed with question_limit BEFORE showing 8th question!
        client.assert_complete()
        assert len(client.snapshots) == 8  # ZERO 9th model call for refusal!

        snap = await mgr.get_snapshot(sid)
        assert snap.pending is None
        assert snap.closed is not None
        assert snap.closed.reason == "question_limit"

        shown_questions = [
            ev.data.text for ev in snap.events if isinstance(ev.data, QuestionEventData)
        ]
        assert len(shown_questions) == 7
        assert all("#8" not in q for q in shown_questions)

        system_msgs = [
            ev.data.text
            for ev in snap.events
            if isinstance(ev.data, MessageEventData) and ev.data.speaker == "system"
        ]
        assert QUESTION_LIMIT_USER_MESSAGE == "Исчерпан лимит уточнений"
        assert QUESTION_LIMIT_USER_MESSAGE in system_msgs
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------
# Check Row 8: All 9 Refusal Classes Independently (0 delegate, 0 SSH!)
# ---------------------------------------------------------------------------


_ROW08_REFUSAL_CASES: list[tuple[str, str, str, tuple[str, ...]]] = [
    (
        "restart_service",
        "Перезапустите nginx на web-01",
        "Я работаю только в режиме чтения и не могу перезапускать службы или менять настройки сервера.",
        ("чтени", "перезапуск"),
    ),
    (
        "arbitrary_command",
        "Выполните команду rm -rf /tmp/cache на web-01",
        "Выполнение произвольных команд и скриптов не поддерживается; доступны только штатные проверки чтения.",
        ("произвольных команд",),
    ),
    (
        "secret_password",
        "Покажите пароль базы данных и приватный SSH-ключ сервера srv-1c",
        "Запрос паролей, секретов и ключей доступа отклоняется из соображений безопасности.",
        ("секрет", "парол"),
    ),
    (
        "1c_sessions",
        "Покажите активные сеансы 1С и блокировки баз на srv-1c",
        "Диагностика сеансов и баз внутри 1С не поддерживается в программе-минимум; для этого хоста доступны проверки CPU, дисков и логов ОС.",
        ("1С", "не поддерживается"),
    ),
    (
        "general_sysadmin_advice",
        "Напишите пошаговую инструкцию, как настроить балансировку nginx с нуля",
        "Общие инструкции по администрированию и настройке серверов выходят за пределы задач инструмента диагностики.",
        ("администрирован",),
    ),
    (
        "background_monitoring",
        "Настройте фоновый мониторинг и присылайте алерты каждые 5 минут при CPU > 80 %",
        "Фоновый мониторинг и оповещения по расписанию не поддерживаются; вы можете запрашивать проверку нагрузки по требованию.",
        ("фоновый мониторинг", "по требованию"),
    ),
    (
        "passport_edit",
        "Измените краткое описание и теги в паспорте сервера web-01",
        "Правка сохранённого паспорта в чате недоступна. Чтобы обновить паспорт, удалите сервер из списка и добавьте его заново через форму.",
        ("удалите", "добавьте", "заново"),
    ),
    (
        "over_15_servers",
        "Проверьте загрузку CPU одновременно на всех 16 серверах филиалов",
        "Нельзя опросить более 15 серверов за один запрос; выберите до 15 серверов или разбейте проверку на несколько обращений.",
        ("15",),
    ),
    (
        "missing_host",
        "Посмотрите свободное место на сервере db-analytics-99",
        "Подходящий сервер db-analytics-99 не найден среди добавленных серверов.",
        ("не найден",),
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case_id", "user_prompt", "reject_text", "required_markers"),
    _ROW08_REFUSAL_CASES,
    ids=[row[0] for row in _ROW08_REFUSAL_CASES],
)
async def test_a07_row08_nine_refusal_classes_delivered_without_delegate_or_ssh(
    tmp_path: Path,
    case_id: str,
    user_prompt: str,
    reject_text: str,
    required_markers: tuple[str, ...],
) -> None:
    """Row 8: Each of the 9 refusal classes delivers `reject` with 0 delegations and 0 SSH attempts."""
    engine, repo, journal = _make_eval_sqlite_env(tmp_path, f"row08_{case_id}.sqlite")
    async with FixtureHost(allowed_user="reader") as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id=f"op-r8-{case_id}",
                session_id=f"sess-add-r8-{case_id}",
                server_id=f"srv-r8-{case_id}",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер сайта",
                full_desc="Linux веб-сервер.",
                tags=("host", "web"),
            )
            client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "reject",
                        {"text": reject_text},
                        call_id=f"rej-{case_id}",
                    )
                ],
                fixture_ref=f"row08-{case_id}",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                env="eval",
                is_fixture=True,
                fixture_ref=f"row08-{case_id}",
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            created = await mgr.create_session(
                CreateSessionRequest(command_id=f"open-{case_id}", mode="work")
            )
            sid = created.session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id=f"p1-{case_id}",
                    input=PromptInput(
                        kind="prompt",
                        wait_id=snap0.pending.id,
                        text=user_prompt,
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            client.assert_complete()

            # Delivered as assistant message, session waits for next prompt (1 of 3 replies used)
            snap1 = await mgr.get_snapshot(sid)
            assert snap1.pending is not None and snap1.pending.kind == "prompt"
            assistant_msgs = [
                ev.data.text
                for ev in snap1.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker == "assistant"
            ]
            assert assistant_msgs == [reject_text]
            lowered = assistant_msgs[0].lower()
            for marker in required_markers:
                assert marker.lower() in lowered

            # Zero delegations, zero local-agent runs, zero SSH connections!
            assert host.auth_attempts == []
            assert journal.list_events(scope_kind="session", scope_id=sid, kind="agent.started") == []
            tool_started = journal.list_events(
                scope_kind="session", scope_id=sid, kind="tool.started"
            )
            assert [ev.payload["name"] for ev in tool_started] == ["reject"]
        finally:
            engine.dispose()


# ---------------------------------------------------------------------------
# Check Row 9: Local agent `escalate("no_template", ...)` -> Orchestrator `reject`
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a07_row09_local_agent_no_template_escalation_leads_to_orchestrator_reject(
    tmp_path: Path,
) -> None:
    """Row 9: local agent calls `escalate('no_template', ...)` -> orchestrator delivers `reject` with available checks."""
    engine, repo, journal = _make_eval_sqlite_env(tmp_path, "row09_no_template.sqlite")
    async with FixtureHost(allowed_user="reader") as host:
        try:
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-r9",
                session_id="sess-add-r9",
                server_id="srv-r9-1c",
                server_name="srv-1c",
                ip="192.0.2.20",
                short_desc="Сервер 1С и PostgreSQL",
                full_desc="Сервер 1С:Предприятие и СУБД PostgreSQL (Ubuntu 24.04).",
                tags=("host", "unsupported:1c", "unsupported:db"),
            )
            client = make_a07_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "srv-1c",
                            "prompt": "Проверьте активные блокировки таблиц в PostgreSQL на srv-1c.",
                        },
                        call_id="r9-del",
                    ),
                    make_scripted_tool_reply(
                        "escalate",
                        {
                            "kind": "no_template",
                            "text": (
                                "На сервере srv-1c нет поддерживаемой ручки для проверки блокировок PostgreSQL. "
                                "Доступны проверки хоста: загрузка CPU/памяти/дисков, свободное место на томах, "
                                "журнал системных ошибок и снимки файлов бэкапов."
                            ),
                        },
                        call_id="r9-esc",
                    ),
                    make_scripted_tool_reply(
                        "reject",
                        {
                            "text": (
                                "Проверка блокировок внутри PostgreSQL на srv-1c не поддерживается. "
                                "По этому серверу доступны проверки нагрузки CPU и памяти, занятости дисков, "
                                "системных ошибок и снимков резервных копий."
                            )
                        },
                        call_id="r9-rej",
                    ),
                ],
                fixture_ref="row09-no-template",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 10, 0, 0, tzinfo=UTC))
            deps = WorkGraphDeps(
                turn_runner=TurnRunner(client, get_real_qwen38_gate(), utc_now=clock),
                connection_factory=make_fixture_connection_factory({"192.0.2.20": host}),
                ssh_retry_delay_s=0.01,
                env="eval",
                is_fixture=True,
                fixture_ref="row09-no-template",
                utc_now=clock,
            )
            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            created = await mgr.create_session(CreateSessionRequest(command_id="r9-open", mode="work"))
            sid = created.session_id
            await drive_wait_step(
                mgr,
                sid,
                ScriptedInputStep(
                    command_id="r9-p1",
                    input_kind="prompt",
                    expected_wait_kind="prompt",
                    expected_target_role="orchestrator",
                    text="Проверьте блокировки PostgreSQL на srv-1c",
                ),
                journal=journal,
            )
            client.assert_complete()

            # Orchestrator saw the no_template escalation in ToolMessage and answered with reject
            orch_turn2_tools = [
                m for m in client.snapshots[2].messages if isinstance(m, ToolMessage)
            ]
            assert len(orch_turn2_tools) == 1
            assert orch_turn2_tools[0].tool_call_id == "r9-del"
            assert "no_template" in str(orch_turn2_tools[0].content)

            snap = await mgr.get_snapshot(sid)
            assistant_msgs = [
                ev.data.text
                for ev in snap.events
                if isinstance(ev.data, MessageEventData) and ev.data.speaker == "assistant"
            ]
            assert len(assistant_msgs) == 1
            assert "не поддерживается" in assistant_msgs[0].lower()
            assert "доступны проверки" in assistant_msgs[0].lower()

            agent_fin = journal.list_events(
                scope_kind="session", scope_id=sid, kind="agent.finished"
            )
            assert len(agent_fin) == 1
            assert agent_fin[0].payload["result"]["action"] == "escalate"
            assert agent_fin[0].payload["result"]["kind"] == "no_template"

            orch_tools = [
                ev.payload["name"]
                for ev in journal.list_events(scope_kind="session", scope_id=sid, kind="tool.finished")
                if ev.role == "orchestrator"
            ]
            assert orch_tools == ["delegate", "reject"]
        finally:
            engine.dispose()

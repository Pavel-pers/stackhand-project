"""Live A06 <-> I06 integration tests wiring `build_work_graph` to real `stackhand.inference.ScriptedAttemptClient`.

Exercises the production Group I Phase I-4 (`I06`) scripted model seam directly with zero custom
test queue: `ScriptedAttemptClient`, `ScriptedStep`, `ScriptedProvenance`, `make_scripted_tool_reply`,
`make_scripted_failure`, `.assert_complete()`, `ScriptedQueueExhaustedError`, and `ScriptedQueueLeftoverError`,
wired end-to-end into `TurnRunner`, `build_work_graph`, `LangGraphSessionRunner`, `SessionManager`,
`ServerRepository`, and `JournalStore`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stackhand.agents import (
    DelegateRequest,
    SessionBudgetRegistry,
    WorkGraphDeps,
    build_work_graph,
    load_orchestrator_prompt,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.schemas import (
    CreateSessionRequest,
    PromptInput,
    ReplyInput,
    SessionInputRequest,
)
from stackhand.app.sessions import SessionManager
from stackhand.inference import (
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedQueueExhaustedError,
    ScriptedQueueLeftoverError,
    ScriptedStep,
    TurnRunner,
    make_scripted_failure,
    make_scripted_tool_reply,
)

from .helpers_a03 import (
    default_test_model_config,
    get_real_qwen38_gate,
    make_sqlite_env,
    read_dispatch_validations,
    seed_committed_server,
    step_utc_clock,
)


async def test_a06_live_integration_with_real_i06_scripted_attempt_client(
    tmp_path: Path,
) -> None:
    """Real `build_work_graph` + `SessionManager` + `TurnRunner` wired directly to I-4 `ScriptedAttemptClient`."""
    engine, repo, journal = make_sqlite_env(tmp_path, "i06_live.sqlite")
    try:
        seed_committed_server(
            repo,
            operation_id="op-i06-1",
            session_id="sess-add-i06-1",
            server_id="srv-site-prod",
            server_name="site",
            ip="192.0.2.10",
            short_desc="Боевой веб-сервер сайта",
            tags=("host", "web"),
            tags_short_desc={"host": "Продакшн Linux", "web": "nginx основного сайта"},
        )
        seed_committed_server(
            repo,
            operation_id="op-i06-2",
            session_id="sess-add-i06-2",
            server_id="srv-site-stage",
            server_name="site",
            ip="192.0.2.11",
            short_desc="Тестовый веб-сервер сайта",
            tags=("host", "web"),
            tags_short_desc={"host": "Стенд Linux", "web": "nginx тестового сайта"},
        )

        provenance = ScriptedProvenance(
            fixture_ref="tests/chain/a03/i06-orientation",
            leaf_version="v0.4-a03",
        )
        i06_client = ScriptedAttemptClient(
            steps=(
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "ask-user",
                        {
                            "question": (
                                "Подходят два сервера site: 192.0.2.10 (боевой) и "
                                "192.0.2.11 (тестовый). Какой проверить?"
                            )
                        },
                        call_id="i06-call-ask",
                        thinking="I06-T1: уточняю выбор среди двух серверов site.",
                    ),
                    label="ask_ambiguous_site",
                ),
                # Simulate transient network error on attempt 1 -> automatic byte-identical retry on attempt 2!
                ScriptedStep(
                    outcome=make_scripted_failure("network", "Simulated I06 network reset"),
                    label="delegate_network_fail",
                ),
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "delegate",
                        {
                            "server-name": "site",
                            "prompt": "IP 192.0.2.10\nПроверьте текущую загрузку CPU и активные процессы.",
                        },
                        call_id="i06-call-delegate",
                        thinking="I06-T2: делегирую на выбранный 192.0.2.10.",
                    ),
                    label="delegate_retry_ok",
                ),
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На site (192.0.2.10) 27 октября в 10:00 МСК разовый замер ОС "
                                "показал загрузку CPU 24 % для всего хоста. Активный процесс — worker "
                                "(отдельная доля не указана)."
                            )
                        },
                        call_id="i06-call-answer",
                        thinking="I06-T3: сообщаю итог замера 24 % и worker.",
                    ),
                    label="answer_final",
                ),
            ),
            config=default_test_model_config(),
            provenance=provenance,
        )

        delegations: list[DelegateRequest] = []

        async def stub_delegate(req: DelegateRequest) -> str:
            delegations.append(req)
            return (
                "27 октября в 10:00 МСК разовый замер ОС показал общую загрузку CPU 24 %. "
                "Наиболее активный процесс — worker. Его доля в сводке не указана."
            )

        clock = step_utc_clock()
        prompt_tmpl = load_orchestrator_prompt()
        budgets = SessionBudgetRegistry()
        turn_runner = TurnRunner(i06_client, get_real_qwen38_gate(), utc_now=clock)
        deps = WorkGraphDeps(
            turn_runner=turn_runner,
            delegate_handler=stub_delegate,
            instruction=prompt_tmpl,
            budget_registry=budgets,
            env="eval",
            is_fixture=True,
            fixture_ref=provenance.to_fixture_ref(),
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        async with i06_client:
            sid = (
                await mgr.create_session(CreateSessionRequest(command_id="c-i06-open", mode="work"))
            ).session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-i06-p1",
                    input=PromptInput(
                        kind="prompt", wait_id=snap0.pending.id, text="Что грузит сайт сейчас?"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_q = await mgr.get_snapshot(sid)
            assert snap_q.pending is not None and snap_q.pending.kind == "question"

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-i06-r1",
                    input=ReplyInput(
                        kind="reply", wait_id=snap_q.pending.id, text="Боевой 192.0.2.10"
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)
            snap_done = await mgr.get_snapshot(sid)

        # Verify I-4 ScriptedAttemptClient invariants (zero HTTP calls, exact consumption, byte-identical retry)
        i06_client.assert_complete()
        assert i06_client.http_requests_count == 0
        assert i06_client.consumed_count == 4
        assert len(i06_client.snapshots) == 4
        assert i06_client.snapshots[1].body_sha256 == i06_client.snapshots[2].body_sha256
        assert [s.label for s in i06_client.snapshots] == [
            "ask_ambiguous_site",
            "delegate_network_fail",
            "delegate_retry_ok",
            "answer_final",
        ]

        # Verify budget & delegation
        budget = budgets.get(sid)
        assert budget is not None and budget.used == 4
        assert len(delegations) == 1
        assert delegations[0].target.server_id == "srv-site-prod"
        assert delegations[0].target.ip == "192.0.2.10"

        # Verify U02 JournalStore recorded scripted provenance & scrubbed live-only engine metrics
        started = journal.list_events(scope_kind="session", scope_id=sid, kind="model.started")
        finished = journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
        assert len(started) == 4
        assert len(finished) == 4
        for ev in (*started, *finished):
            assert ev.is_fixture is True
            assert ev.fixture_ref == provenance.to_fixture_ref()
            assert ev.payload["prompt_hash"] == prompt_tmpl.version_hash
            assert ev.payload["model"] is None
            assert ev.payload["model_hash"] is None
        for ev in finished:
            assert ev.payload["prompt_eval_count"] is None
            assert ev.payload["eval_count"] is None
            assert ev.payload["total_duration"] is None

        # Verify validations & final snapshot
        validations = read_dispatch_validations(engine, sid)
        assert len(validations) == 3
        assert all(v.format_valid == 1 and v.executed == 1 for v in validations)
        assert snap_done.closed is None
        assert snap_done.pending is not None and snap_done.pending.kind == "prompt"
    finally:
        engine.dispose()


async def test_a06_with_i06_scripted_client_detects_exhaustion_and_leftovers(
    tmp_path: Path,
) -> None:
    """Real I-4 `ScriptedAttemptClient.assert_complete()` catches both extra calls and unconsumed leftovers."""
    engine, repo, journal = make_sqlite_env(tmp_path, "i06_strict.sqlite")
    try:
        clock = step_utc_clock()

        # 1. Queue exhaustion: Turn 1 invalid -> graph requests retry Turn 2 -> I-4 records violation!
        exhausted_client = ScriptedAttemptClient(
            steps=(
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer-user", {"text": 999}, call_id="i06-bad-type"
                    )
                ),
            ),
            config=default_test_model_config(),
            provenance=ScriptedProvenance(
                fixture_ref="tests/chain/a03/exhausted",
                leaf_version="v0.4-a03",
            ),
        )
        mgr_ex = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(
                work_graph=build_work_graph(
                    WorkGraphDeps(
                        turn_runner=TurnRunner(
                            exhausted_client, get_real_qwen38_gate(), utc_now=clock
                        ),
                        env="eval",
                        is_fixture=True,
                        utc_now=clock,
                    )
                )
            ),
        )
        sid_ex = (
            await mgr_ex.create_session(CreateSessionRequest(command_id="c-ex-open", mode="work"))
        ).session_id
        snap_ex0 = await mgr_ex.get_snapshot(sid_ex)
        assert snap_ex0.pending is not None
        await mgr_ex.submit_input(
            sid_ex,
            SessionInputRequest(
                command_id="c-ex-p1",
                input=PromptInput(kind="prompt", wait_id=snap_ex0.pending.id, text="Тест"),
            ),
        )
        await mgr_ex.wait_for_background_step(sid_ex)

        with pytest.raises(ScriptedQueueExhaustedError):
            exhausted_client.assert_complete()

        # 2. Leftover unconsumed step: queue has 2 steps, dialog finishes turn in 1 step -> Leftover error!
        leftover_client = ScriptedAttemptClient(
            steps=(
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer-user", {"text": "Готово."}, call_id="i06-ok-1"
                    )
                ),
                ScriptedStep(
                    outcome=make_scripted_tool_reply(
                        "answer-user", {"text": "Лишний шаг."}, call_id="i06-unused-2"
                    )
                ),
            ),
            config=default_test_model_config(),
            provenance=ScriptedProvenance(
                fixture_ref="tests/chain/a03/leftover",
                leaf_version="v0.4-a03",
            ),
        )
        mgr_lo = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(
                work_graph=build_work_graph(
                    WorkGraphDeps(
                        turn_runner=TurnRunner(
                            leftover_client, get_real_qwen38_gate(), utc_now=clock
                        ),
                        env="eval",
                        is_fixture=True,
                        utc_now=clock,
                    )
                )
            ),
        )
        sid_lo = (
            await mgr_lo.create_session(CreateSessionRequest(command_id="c-lo-open", mode="work"))
        ).session_id
        snap_lo0 = await mgr_lo.get_snapshot(sid_lo)
        assert snap_lo0.pending is not None
        await mgr_lo.submit_input(
            sid_lo,
            SessionInputRequest(
                command_id="c-lo-p1",
                input=PromptInput(kind="prompt", wait_id=snap_lo0.pending.id, text="Тест"),
            ),
        )
        await mgr_lo.wait_for_background_step(sid_lo)

        with pytest.raises(ScriptedQueueLeftoverError):
            leftover_client.assert_complete()
    finally:
        engine.dispose()

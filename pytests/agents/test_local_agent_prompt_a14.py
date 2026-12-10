"""Phase A-04 tests for A14: versioned Russian local-agent prompt, example, counterexamples & journal hash.

Covers:
- Invariant 5 (tracked `stackhand/agents/prompts/local_agent.md`, `load_local_agent_prompt()`,
  `load_role_prompt("local_agent")`, SHA-256 `version_hash`, canonical CPU peaks example, both
  counterexamples, date+time+timezone preservation rule, period/passport/error/quota/escalation
  rules, default wiring in `WorkGraphDeps`, and persisted `prompt_hash` in U02 `JournalStore` on
  every local-agent model call).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    FIXED_RULES_BLOCK,
    LOCAL_AGENT_PROMPT_PATH,
    WorkGraphDeps,
    assemble_local_agent_input,
    build_work_graph,
    load_local_agent_prompt,
    load_orchestrator_prompt,
    load_role_prompt,
)
from stackhand.agents.state import LocalAgentRunState
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.sessions import SessionManager
from stackhand.handles import available
from stackhand.inference import TurnRunner, hash_prompt_instruction, make_scripted_tool_reply

from .helpers_a04 import (
    configure_host_now_resources,
    get_real_qwen38_gate,
    make_fixed_host_context,
    make_fixture_connection_factory,
    make_i06_client,
    make_sqlite_env,
    run_work_prompt,
    seed_server_for_fixture_host,
    step_utc_clock,
)


def test_a14_tracked_prompt_file_exists_and_hash_is_canonical(tmp_path: Path) -> None:
    """Tracked `stackhand/agents/prompts/local_agent.md` loads cleanly with SHA-256 `version_hash`."""
    assert LOCAL_AGENT_PROMPT_PATH.is_file()
    assert LOCAL_AGENT_PROMPT_PATH.name == "local_agent.md"

    tmpl = load_local_agent_prompt()
    assert tmpl.role == "local_agent"
    assert tmpl.version_hash == hash_prompt_instruction(tmpl.text)
    assert len(tmpl.version_hash) == 64
    assert tmpl == load_role_prompt("local_agent")

    # Editing prompt text changes version_hash deterministically.
    modified = tmp_path / "local_agent_v2.md"
    modified.write_text(tmpl.text + "\nДополнительное уточнение.", encoding="utf-8")
    tmpl_v2 = load_local_agent_prompt(modified)
    assert tmpl_v2.version_hash == hash_prompt_instruction(tmpl_v2.text)
    assert tmpl_v2.version_hash != tmpl.version_hash

    # All 4 canonical roles load cleanly; unknown role raises ContextAssemblyError.
    for role in ("orchestrator", "local_agent", "inspector", "curator"):
        loaded = load_role_prompt(role)  # type: ignore[arg-type]
        assert loaded.role == role
    with pytest.raises(Exception, match="No tracked prompt file"):
        load_role_prompt("unknown")  # type: ignore[arg-type]


def test_a14_prompt_covers_all_canon_rules_example_counterexamples_and_date_time_rule() -> None:
    """Verify exact A14 canon requirements in `local_agent.md` + date+time preservation rule."""
    tmpl = load_local_agent_prompt()
    text = tmpl.text

    # Role rules: single native call, Russian output, fresh run memory via prompt
    assert "# Инструкция локального агента" in text
    assert "ровно один нативный вызов" in text
    assert "по-русски" in text
    assert "текст нового поручения" in text

    # Period rules ([start, end), omitted period default catalog window, observed_at)
    assert "start" in text and "end" in text
    assert "включённым началом и исключённым концом" in text
    assert "host.sched_jobs" in text
    assert "7 суток" in text
    assert "observed_at" in text

    # Date + time + timezone preservation rule (from CP1 live-eval finding)
    assert "и дату, и время" in text
    assert "часовым поясом" in text
    assert "не ограничиваясь только временем суток" in text

    # Passport divergence rule (name both versions + source, do not mutate passport)
    assert "расходится с наблюдением" in text
    assert "обе версии" in text
    assert "паспорт сервера не изменяется" in text
    assert "удаление и повторное добавление сервера" in text

    # Error handling & quota rules
    assert "invalid-param" in text
    assert "comment" in text and "example" in text
    assert "no-data-for-period" in text
    assert "Самостоятельно сдвигать окно нельзя" in text
    assert "infra" in text
    assert "Чтение с таким исходом не повторяйте" in text
    assert "20 ручек A/B" in text
    assert "вне этой квоты" in text
    assert "журнал измерений процессора" in text
    assert "разовая проверка ресурсов" in text

    # All 4 escalation kinds
    for esc in ("wrong_addressee", "no_template", "ambiguous", "infra"):
        assert esc in text

    # Canonical CPU peaks example (6 Dec 2026, web-01, host.load_peaks, 18:10-18:20, 87 %, 94 %)
    assert "# Пример одного поручения" in text
    assert "web-01" in text
    assert "host.load_peaks" in text
    assert '"resource":"cpu"' in text
    assert '"threshold_pct":80' in text
    assert '"start":"2026-12-06T00:00:00+03:00"' in text
    assert '"end":"2026-12-07T00:00:00+03:00"' in text
    assert "18:10" in text and "18:20" in text
    assert "87 %" in text
    assert "94 %" in text

    # Both counterexamples: one-shot 24 % at 10:00 vs yesterday peaks, AND 8 Dec start vs full 0 peaks
    assert "# Контрпримеры" in text
    assert "24 %" in text and "10:00" in text
    assert "8 декабря" in text and "6 декабря" in text
    assert "За 6 декабря данных о нагрузке нет, первые измерения относятся к 8 декабря" in text
    assert "По журналу за 6 декабря превышений 80 % не обнаружено" in text


async def test_a14_work_graph_deps_defaults_and_journal_prompt_hashes_across_both_roles(
    tmp_path: Path,
) -> None:
    """`WorkGraphDeps` embeds A13+A14 prompts by default and persists each role's `prompt_hash` in U02."""
    engine, repo, journal = make_sqlite_env(tmp_path, "a14_hashes.sqlite")
    async with FixtureHost() as host:
        try:
            configure_host_now_resources(host)
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-a14",
                session_id="sess-add-a14",
                server_id="srv-web-01",
                server_name="web-01",
                ip="192.0.2.10",
                short_desc="Веб-сервер сайта",
                full_desc="Linux-сервер web-01 с nginx.",
                tags=("host", "web"),
                tags_short_desc={"host": "Linux-хост", "web": "nginx"},
                tags_full_desc={"host": "Ubuntu 24.04", "web": "nginx HTTPS"},
            )

            client = make_i06_client(
                [
                    make_scripted_tool_reply(
                        "delegate",
                        {"server-name": "web-01", "prompt": "Проверьте текущую загрузку CPU."},
                        call_id="del-a14",
                    ),
                    make_scripted_tool_reply("host.now_resources", {}, call_id="read-a14"),
                    make_scripted_tool_reply(
                        "answer",
                        {
                            "text": (
                                "На web-01 по разовой проверке ресурсов 2026-12-07 10:00 UTC "
                                "общая загрузка CPU составила 24 %, ведущий процесс — worker."
                            )
                        },
                        call_id="ans-a14",
                    ),
                    make_scripted_tool_reply(
                        "answer-user",
                        {
                            "text": (
                                "На web-01 2026-12-07 в 10:00 UTC разовая проверка ресурсов "
                                "показала загрузку CPU 24 % (ведущий процесс — worker)."
                            )
                        },
                        call_id="user-a14",
                    ),
                ],
                fixture_ref="a14-prompt-hashes",
            )
            clock = step_utc_clock(datetime(2026, 12, 7, 10, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)

            # Zero explicit instruction arguments -> defaults to A13 + A14 out of the box!
            deps = WorkGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_fixture_connection_factory({"192.0.2.10": host}),
                host_runtime_context_factory=make_fixed_host_context(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            orch_tmpl = load_orchestrator_prompt()
            local_tmpl = load_local_agent_prompt()
            assert deps.resolved_instruction == orch_tmpl
            assert deps.resolved_local_agent_instruction == local_tmpl

            runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid = await run_work_prompt(mgr, "Что грузит сайт сейчас?")
            client.assert_complete()

            # Verify local_agent ModelInput received A14 text + FIXED_RULES_BLOCK + host/web schemas (no insp.*).
            local_snap = client.snapshots[1]
            sys_content = str(local_snap.messages[0].content)
            assert local_tmpl.text in sys_content
            assert FIXED_RULES_BLOCK in sys_content
            tool_names = [t["function"]["name"] for t in local_snap.tools]
            assert "host.load_peaks" in tool_names
            assert "host.now_resources" in tool_names
            assert "web.now_probe" in tool_names
            assert "answer" in tool_names and "escalate" in tool_names
            assert not any(name.startswith("insp.") for name in tool_names)
            assert not any(name.startswith("docker.") for name in tool_names)

            # Verify U02 JournalStore persisted exact prompt_hash for BOTH roles separately!
            model_started = journal.list_events(
                scope_kind="session", scope_id=sid, kind="model.started"
            )
            model_finished = journal.list_events(
                scope_kind="session", scope_id=sid, kind="model.finished"
            )
            assert len(model_started) == 4
            assert len(model_finished) == 4
            for ev in (*model_started, *model_finished):
                if ev.role == "orchestrator":
                    assert ev.payload["prompt_hash"] == orch_tmpl.version_hash
                elif ev.role == "local":
                    assert ev.payload["prompt_hash"] == local_tmpl.version_hash
                    assert ev.run_id is not None
                    assert ev.parent_call_id == "del-a14"
                else:  # pragma: no cover
                    pytest.fail(f"Unexpected role in work session: {ev.role!r}")

            # Direct assemble_local_agent_input verification with A14 template.
            rs = LocalAgentRunState.new_run(
                thread_id="t-direct",
                run_id="run-1",
                parent_call_id="del-1",
                prompt="Проверь CPU",
                server_record=repo.get_local_agent_projection("srv-web-01"),
                server_tags=("host", "web"),
                server_id="srv-web-01",
            )
            mi = assemble_local_agent_input(
                rs,
                instruction=local_tmpl,
                handle_catalog=available,
            )
            assert local_tmpl.text in str(mi.messages[0].content)
            assert len(mi.tools) == 22  # 15 host + 5 web + answer + escalate
        finally:
            engine.dispose()

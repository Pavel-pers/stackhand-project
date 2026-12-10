"""Phase A-03 tests for A13: versioned Russian orchestrator prompt, example/counterexample, and journal hash.

Covers:
- Invariant 4 (A13 tracked file `stackhand/agents/prompts/orchestrator.md`, `load_orchestrator_prompt`,
  `hash_prompt_instruction`, canonical rules, H06 capabilities, one-shot & counterexample, 4 schemas only,
  and `prompt_hash` persisted in U02 `JournalStore` on every model call).
- Check Row 1 of `docs/plans/A/A-03.md`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from stackhand.agents import (
    FIXED_RULES_BLOCK,
    ORCHESTRATOR_PROMPT_PATH,
    DelegateRequest,
    WorkGraphDeps,
    WorkGraphState,
    assemble_orchestrator_input,
    build_work_graph,
    load_orchestrator_prompt,
    load_role_prompt,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.schemas import CreateSessionRequest, PromptInput, SessionInputRequest
from stackhand.app.sessions import SessionManager
from stackhand.inference import TurnRunner, hash_prompt_instruction

from .helpers_a03 import (
    ScriptedAttemptClient,
    get_real_qwen38_gate,
    make_sqlite_env,
    seed_committed_server,
    step_utc_clock,
    tool_reply,
)


def test_a13_tracked_prompt_file_exists_and_hash_is_canonical(tmp_path: Path) -> None:
    """Tracked `stackhand/agents/prompts/orchestrator.md` loads cleanly with SHA-256 `version_hash`."""
    assert ORCHESTRATOR_PROMPT_PATH.is_file()
    assert ORCHESTRATOR_PROMPT_PATH.name == "orchestrator.md"

    tmpl = load_orchestrator_prompt()
    assert tmpl.role == "orchestrator"
    assert tmpl.version_hash == hash_prompt_instruction(tmpl.text)
    assert len(tmpl.version_hash) == 64
    assert tmpl == load_role_prompt("orchestrator")

    # Editing prompt text changes version_hash deterministically.
    modified = tmp_path / "orchestrator_v2.md"
    modified.write_text(tmpl.text + "\nДополнительное правило.", encoding="utf-8")
    tmpl_v2 = load_orchestrator_prompt(modified)
    assert tmpl_v2.version_hash == hash_prompt_instruction(tmpl_v2.text)
    assert tmpl_v2.version_hash != tmpl.version_hash


def test_a13_orchestrator_prompt_covers_all_canon_rules_and_examples() -> None:
    """Verify exact A13 content requirements against `orchestrator.md` and H06 `handle-descriptions.md`."""
    tmpl = load_orchestrator_prompt()
    text = tmpl.text

    # Role tone & single native call rule
    assert "по-русски" in text
    assert "на «вы»" in text
    assert "без эмодзи" in text
    assert "ровно один нативный вызов" in text

    # answer-user rules (passport, capabilities, server count, 1C/DBMS location)
    assert "answer-user" in text
    assert "из описания" in text
    assert "Что вы умеете?" in text
    assert "Сколько у нас серверов?" in text
    assert "1С" in text and "СУБД" in text

    # H06-aligned plain-Russian capabilities across host / web / docker without ANY internal handle IDs
    for tag in ("host", "web", "docker"):
        assert tag in text
    assert re.search(r"\b(?:host|web|docker|insp)\.[a-z_]+", text) is None

    # delegate rules, period rules (ISO-8601, UTC default, omitted period), duplicate-name IP rule
    assert "delegate(server-name, prompt)" in text
    assert "ISO 8601" in text
    assert "Последние сутки" in text
    assert "вчера" in text
    assert "UTC" in text
    assert "передайте момент исходного запроса" in text
    assert "IP <канонический IP записи>" in text
    assert "Только при совпадении имён" in text

    # ask-user ambiguity & reject triggers
    assert "ask-user(question)" in text
    assert "имена" in text and "IP" in text
    assert "reject(text)" in text
    assert "15 серверам" in text
    assert "фоновом мониторинге" in text
    assert "удалить сервер из списка и добавить его заново через форму" in text

    # Post-delegation escalations, date+time preservation & limits
    assert "и дату, и время с часовым поясом" in text
    assert "не ограничиваясь только временем суток" in text
    for esc in ("wrong_addressee", "no_template", "ambiguous", "infra"):
        assert esc in text
    assert "15 поручений" in text
    assert "7 вопросов" in text
    assert "Третий суммарный" in text

    # One-shot example (web-01, «Что грузит сайт сейчас?», 24 %, worker without share)
    assert "# Пример одного запроса" in text
    assert "web-01" in text
    assert "Что грузит сайт сейчас?" in text
    assert "24 %" in text
    assert "worker" in text
    assert "отдельной доли в замере нет" in text

    # Counterexample (forbids attributing 24 % CPU to nginx from passport)
    assert "# Контрпример" in text
    assert "nginx" in text
    assert "nginx сейчас занимает 24 % CPU" in text
    assert "по паспорту или по общей загрузке хоста нельзя" in text


async def test_row01_sole_site_a13_system_message_four_schemas_and_journal_prompt_hash(
    tmp_path: Path,
) -> None:
    """Check Row 1: sole `web-01`, A13 example & counterexample in SystemMessage, 4 schemas only, hash in U02."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row01.sqlite")
    try:
        seed_committed_server(
            repo,
            operation_id="op-web-01",
            session_id="sess-add-web-01",
            server_id="srv-web-01",
            server_name="web-01",
            ip="192.0.2.10",
            short_desc="Основной веб-сервер сайта на nginx",
            tags=("host", "web"),
            tags_short_desc={
                "host": "Linux-хост сайта",
                "web": "nginx обслуживает HTTPS-трафик сайта",
            },
        )
        prompt_tmpl = load_orchestrator_prompt()
        delegations: list[DelegateRequest] = []

        async def stub_delegate(req: DelegateRequest) -> str:
            delegations.append(req)
            return (
                "27 октября в 10:00 МСК разовый замер ОС показал общую загрузку CPU 24 %. "
                "Наиболее активный процесс — worker. Его доля в сводке не указана."
            )

        client = ScriptedAttemptClient(
            [
                tool_reply(
                    "delegate",
                    {
                        "server-name": "web-01",
                        "prompt": (
                            "Проверьте текущую загрузку сервера сайта и наиболее активные процессы. "
                            "Верните измеренные значения, момент наблюдения и источник."
                        ),
                    },
                    call_id="call-row01-del",
                    thinking="Единственный сервер сайта — web-01; нужен свежий замер.",
                ),
                tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "На web-01 27 октября в 10:00 МСК разовая проверка ресурсов показала "
                            "общую загрузку процессора 24 %. Самым активным был worker. "
                            "Его отдельной доли в замере нет."
                        )
                    },
                    call_id="call-row01-ans",
                    thinking="Передаю измеренные факты без приписывания доли worker.",
                ),
            ]
        )

        gate = get_real_qwen38_gate()
        clock = step_utc_clock()
        turn_runner = TurnRunner(client, gate, utc_now=clock)
        deps = WorkGraphDeps(
            turn_runner=turn_runner,
            delegate_handler=stub_delegate,
            instruction=prompt_tmpl,
            is_fixture=True,
            fixture_ref="row01-a13",
            utc_now=clock,
        )
        runner = LangGraphSessionRunner(work_graph=build_work_graph(deps))
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

        with client.strict_queue():
            created = await mgr.create_session(
                CreateSessionRequest(command_id="cmd-open-r1", mode="work")
            )
            sid = created.session_id
            snap0 = await mgr.get_snapshot(sid)
            assert snap0.pending is not None and snap0.pending.kind == "prompt"

            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="cmd-p1",
                    input=PromptInput(
                        kind="prompt",
                        wait_id=snap0.pending.id,
                        text="Что грузит сайт сейчас?",
                    ),
                ),
            )
            await mgr.wait_for_background_step(sid)

        # Verify both model turns received exact A13 instruction + counterexample + 4 schemas only
        assert len(client.recorded_attempts) == 2
        for attempt in client.recorded_attempts:
            sys_msg = attempt.model_input.messages[0]
            assert isinstance(sys_msg.content, str)
            assert prompt_tmpl.text in sys_msg.content
            assert FIXED_RULES_BLOCK in sys_msg.content
            assert "Что грузит сайт сейчас?" in sys_msg.content
            assert "nginx сейчас занимает 24 % CPU" in sys_msg.content

            tool_names = [t["function"]["name"] for t in attempt.model_input.tools]
            assert tool_names == ["delegate", "ask-user", "answer-user", "reject"]
            assert not any("." in name for name in tool_names)

        # Verify delegate ran once for unique web-01 without duplicate-name IP header
        assert len(delegations) == 1
        assert delegations[0].server_name == "web-01"
        assert delegations[0].target.server_id == "srv-web-01"
        assert delegations[0].target.disambiguated_by_ip is False

        # Verify U02 JournalStore saved exact prompt_hash on EVERY model.started and model.finished
        started = journal.list_events(scope_kind="session", scope_id=sid, kind="model.started")
        finished = journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
        assert len(started) == 2
        assert len(finished) == 2
        for ev in (*started, *finished):
            assert ev.payload["prompt_hash"] == prompt_tmpl.version_hash
            assert ev.is_fixture is True
            assert ev.fixture_ref == "row01-a13"

        # Verify assemble_orchestrator_input directly with default template matches hash
        ws = WorkGraphState.start(
            thread_id="t-check",
            prompt="Что вы умеете?",
            received_at="2026-10-27T10:00:00Z",
            servers=repo.list_orchestrator_projections(),
        )
        direct_input = assemble_orchestrator_input(ws, instruction=prompt_tmpl)
        assert [t["function"]["name"] for t in direct_input.tools] == [
            "delegate",
            "ask-user",
            "answer-user",
            "reject",
        ]
    finally:
        engine.dispose()


def test_a13_load_role_prompt_rejects_unregistered_role() -> None:
    """`load_role_prompt` loads all 4 canonical roles and raises `ContextAssemblyError` for unknown roles."""
    for role in ("orchestrator", "local_agent", "inspector", "curator"):
        loaded = load_role_prompt(role)  # type: ignore[arg-type]
        assert loaded.role == role
        assert len(loaded.version_hash) == 64

    with pytest.raises(Exception, match="No tracked prompt file"):
        load_role_prompt("unknown")  # type: ignore[arg-type]

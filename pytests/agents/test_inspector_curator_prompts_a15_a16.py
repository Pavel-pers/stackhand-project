"""Phase A-05 tests for Check Row 2, A15 (`inspector.md`), and A16 (`curator.md`).

Verifies:
- Tracked versioned Russian instruction files `stackhand/agents/prompts/inspector.md` and
  `stackhand/agents/prompts/curator.md`, loaders (`load_inspector_prompt`, `load_curator_prompt`,
  `load_role_prompt`), and deterministic SHA-256 `version_hash` (`hash_prompt_instruction`).
- Canonical rules, educational examples (`/backup` -> `/mnt/nas/pg` and Tverskaya 12/18 cafe),
  and counterexamples/boundaries in both files.
- First turns of BOTH roles inside real `build_add_graph` + `LangGraphSessionRunner` + `SessionManager`:
  - Inspector receives A15 prompt + `[Форма]` (3 fields only, NO SSH key) + H03 `[Чек-лист]` +
    12 `insp.*` schemas + `ask-user(question)` (single field) + `submit`.
  - Curator receives A16 prompt + `[Осмотр]` (`artifact` + brief `others` 3 fields only) +
    `QA(question)` (single field) + `confirmation` + `deny`; zero SSH key, zero raw reads,
    zero inspector thinking.
  - Exact `prompt_hash` persisted in U02 `JournalStore` on EVERY `model.started` & `model.finished`
    event for each role!
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    CURATOR_PROMPT_PATH,
    FIXED_RULES_BLOCK,
    INSPECTOR_PROMPT_PATH,
    AddGraphDeps,
    build_add_graph,
    load_curator_prompt,
    load_inspector_prompt,
    load_role_prompt,
)
from stackhand.app.graph_adapter import LangGraphSessionRunner
from stackhand.app.sessions import SessionManager
from stackhand.handles import INSPECTOR_CHECKLIST, available
from stackhand.inference import TurnRunner, hash_prompt_instruction, make_scripted_tool_reply

from .helpers_a05 import (
    admit_and_start_add_session,
    assert_no_secret_leak,
    configure_inspection_host,
    get_real_qwen38_gate,
    make_a05_client,
    make_add_connection_factory,
    make_add_host_context_factory,
    make_sqlite_env,
    seed_server_for_fixture_host,
    step_utc_clock,
)


def test_a15_inspector_prompt_file_rules_example_and_boundaries(tmp_path: Path) -> None:
    """Tracked A15 `inspector.md` loads cleanly, hashes canonically, and covers all canon rules."""
    assert INSPECTOR_PROMPT_PATH.is_file()
    assert INSPECTOR_PROMPT_PATH.name == "inspector.md"

    tmpl = load_inspector_prompt()
    assert tmpl.role == "inspector"
    assert tmpl.version_hash == hash_prompt_instruction(tmpl.text)
    assert len(tmpl.version_hash) == 64
    assert tmpl == load_role_prompt("inspector")

    # Editing text deterministically changes version_hash.
    modified = tmp_path / "inspector_v2.md"
    modified.write_text(tmpl.text + "\nДополнительное правило осмотра.", encoding="utf-8")
    tmpl_v2 = load_inspector_prompt(modified)
    assert tmpl_v2.version_hash == hash_prompt_instruction(tmpl_v2.text)
    assert tmpl_v2.version_hash != tmpl.version_hash

    text = tmpl.text
    # Core rules & actions
    assert "# Инструкция инспектору" in text
    assert "один нативный вызов" in text
    assert "insp.*" in text
    assert "ask-user(question)" in text
    assert "submit(full-desc, tags, tags-full-desc)" in text
    assert "по-русски, на «вы», без внутренних имён инструментов" in text

    # Checklist & tag evidence rules
    assert "insp.path_check" in text
    assert "insp.account_rights" in text
    assert "host" in text and "web" in text and "docker" in text
    assert "Сам по себе установленный пакет не подтверждает наличие настроенного сайта" in text
    assert "unsupported:1c" in text and "unsupported:db" in text
    assert "Вопрос о бэкапах уместен, только когда их подразумевает описание или тег" in text
    assert "до 40 вызовов ручек осмотра и до 10 вопросов" in text

    # Canonical educational example (/backup -> /mnt/nas/pg)
    assert "# Учебный пример одного уточнения" in text
    assert "/backup" in text
    assert "/mnt/nas/pg" in text
    assert "Да, это наш NAS" in text

    # Counterexamples & boundaries
    assert "не переписывай путь самовольно" in text
    assert "Установка логгера" in text
    assert "`host` и `unsupported:1c`" in text


def test_a16_curator_prompt_file_rules_example_and_table(tmp_path: Path) -> None:
    """Tracked A16 `curator.md` loads cleanly, hashes canonically, and covers all canon rules."""
    assert CURATOR_PROMPT_PATH.is_file()
    assert CURATOR_PROMPT_PATH.name == "curator.md"

    tmpl = load_curator_prompt()
    assert tmpl.role == "curator"
    assert tmpl.version_hash == hash_prompt_instruction(tmpl.text)
    assert len(tmpl.version_hash) == 64
    assert tmpl == load_role_prompt("curator")

    modified = tmp_path / "curator_v2.md"
    modified.write_text(tmpl.text + "\nДополнительное правило куратора.", encoding="utf-8")
    tmpl_v2 = load_curator_prompt(modified)
    assert tmpl_v2.version_hash == hash_prompt_instruction(tmpl_v2.text)
    assert tmpl_v2.version_hash != tmpl.version_hash

    text = tmpl.text
    # Core rules & actions
    assert "# Инструкция куратору" in text
    assert "один нативный вызов" in text
    assert "`QA`, `confirmation` или `deny`" in text
    assert "по-русски, на «вы», без внутренних терминов" in text

    # Word limits & quota rules
    assert "от одного до четырёх слов" in text
    assert "от одного до 49 слов" in text
    assert "длиной до 30 слов" in text
    assert "1–4 слова" in text
    assert "1–49" in text
    assert "1–30" in text
    assert "Лимит — пять `QA`" in text
    assert "до трёх вызовов `confirmation`" in text
    assert "last_card" in text
    assert "Совпадение тегов само по себе не требует вопроса" in text

    # Remark rules (name & short-desc only; else deny)
    assert "В этой карточке можно поправить название и общее описание. Изменить тег здесь нельзя. Добавление отменено" in text
    assert "`QA` на этом переходе недоступен" in text

    # Canonical educational example (Tverskaya 12 vs 18)
    assert "# Учебный пример от уточнения до карточки" in text
    assert "Кафе Тверская 12" in text
    assert "У нового кафе дом 18" in text
    assert "Кафе Тверская 18" in text
    assert "Кассовый сервер кафе на Тверской, 18" in text

    # Disambiguation pair: missing house number vs different exact addresses 12 & 18
    assert "Если у нового кафе нет номера дома" in text
    assert "разные точные адреса 12 и 18" in text
    assert "Касса Тверская 18" in text
    assert "Уберите тег Docker" in text
    assert "Передумал, не добавляйте" in text
    assert "`decline`" in text


async def test_row02_first_turns_both_roles_schemas_no_ssh_key_and_journal_hashes(
    tmp_path: Path,
) -> None:
    """Row 2: First turns of inspector & curator carry exact prompts, single-field ask-user/QA, no SSH key, exact hashes in U02."""
    engine, repo, journal = make_sqlite_env(tmp_path, "row02_first_turns.sqlite")
    async with FixtureHost() as host:
        try:
            configure_inspection_host(host, allowed_profiles=("host",))
            seed_server_for_fixture_host(
                repo,
                host,
                operation_id="op-neighbor-1",
                session_id="sess-neighbor-1",
                server_id="srv-neighbor-1",
                server_name="Кафе Тверская 12",
                ip="192.0.2.12",
                short_desc="Кассовый сервер кафе на Тверской, 12",
                full_desc="Секретный полный паспорт соседа FULL-NEIGHBOR-CANARY",
                tags=("host",),
                tags_short_desc={"host": "Linux, касса дома 12"},
                tags_full_desc={"host": "Полное описание тега соседа TAG-FULL-NEIGHBOR-CANARY"},
            )

            insp_tmpl = load_inspector_prompt()
            cur_tmpl = load_curator_prompt()

            client = make_a05_client(
                [
                    # Turn 1 (Inspector): read real insp.hardware
                    make_scripted_tool_reply(
                        "insp.hardware",
                        {},
                        call_id="insp-hw-1",
                        thinking="INSPECTOR-THINKING-CANARY проверяю железо.",
                    ),
                    # Turn 2 (Inspector): submit artifact -> handoff to curator
                    make_scripted_tool_reply(
                        "submit",
                        {
                            "full-desc": "Кассовый Linux-сервер кафе на Тверской, 18.",
                            "tags": ["host"],
                            "tags-full-desc": {
                                "host": "Ubuntu 22.04, 2 vCPU, 8 ГБ RAM, служба кассы."
                            },
                        },
                        call_id="insp-sub-1",
                        thinking="INSPECTOR-THINKING-SUBMIT-CANARY передаю артефакт.",
                    ),
                    # Turn 3 (Curator): issue confirmation card (pauses at wait_card)
                    make_scripted_tool_reply(
                        "confirmation",
                        {
                            "server-name": "Кафе Тверская 18",
                            "short-desc": "Кассовый сервер кафе на Тверской, 18",
                            "tags-short-desc": {"host": "Linux, работает служба кассы."},
                        },
                        call_id="cur-card-1",
                        thinking="CURATOR-THINKING-CANARY формирую карточку.",
                    ),
                ],
                fixture_ref="row02-first-turns",
            )
            clock = step_utc_clock(datetime(2026, 12, 8, 8, 0, 0, tzinfo=UTC))
            turn_runner = TurnRunner(client, get_real_qwen38_gate(), utc_now=clock)

            # Default deps: zero explicit instruction args -> loads A15 + A16 automatically!
            deps = AddGraphDeps(
                turn_runner=turn_runner,
                connection_factory=make_add_connection_factory(host),
                host_runtime_context_factory=make_add_host_context_factory(),
                ssh_retry_delay_s=0.01,
                utc_now=clock,
            )
            assert deps.resolved_inspector_instruction == insp_tmpl
            assert deps.resolved_curator_instruction == cur_tmpl

            runner = LangGraphSessionRunner(add_graph=build_add_graph(deps))
            mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)

            sid, raw_key = await admit_and_start_add_session(
                mgr,
                host,
                conn_ip="192.0.2.50",
                description="Кассовый сервер кафе на Тверской, 18",
                operation_id="op-row02",
            )
            client.assert_complete()

            assert len(client.snapshots) == 3

            # --- Inspect Turn 1: Inspector first ModelInput ---
            insp_snap = client.snapshots[0]
            insp_sys = str(insp_snap.messages[0].content)
            insp_task = str(insp_snap.messages[1].content)
            assert insp_tmpl.text in insp_sys
            assert FIXED_RULES_BLOCK in insp_sys
            assert 'Осталось попыток — {"ask-user":10,"read":40}' in insp_sys
            assert "[Форма]\n" in insp_task
            assert "[Чек-лист]\n" in insp_task
            for item in INSPECTOR_CHECKLIST:
                for handle_name in item.handles:
                    assert handle_name in insp_task

            # Verify exact inspector tools: 12 insp.* + ask-user + submit = 14
            insp_tools_by_name = {t["function"]["name"]: t for t in insp_snap.tools}
            expected_insp_handles = set(available("inspector").keys())
            assert len(expected_insp_handles) == 12
            assert set(insp_tools_by_name.keys()) == expected_insp_handles | {"ask-user", "submit"}

            # ask-user has strictly ONE property `question`!
            ask_params = insp_tools_by_name["ask-user"]["function"]["parameters"]
            assert list(ask_params["properties"].keys()) == ["question"]
            assert ask_params["required"] == ["question"]
            assert ask_params["additionalProperties"] is False

            # Neighbor server data must NEVER appear in inspector's context!
            assert "Кафе Тверская 12" not in insp_task
            assert "FULL-NEIGHBOR-CANARY" not in insp_snap.prepared.body.decode("utf-8")

            # --- Inspect Turn 3: Curator first ModelInput ---
            cur_snap = client.snapshots[2]
            cur_sys = str(cur_snap.messages[0].content)
            cur_task = str(cur_snap.messages[1].content)
            cur_body = cur_snap.prepared.body.decode("utf-8")
            assert cur_tmpl.text in cur_sys
            assert FIXED_RULES_BLOCK in cur_sys
            assert 'Осталось попыток — {"QA":5,"confirmation":3}' in cur_sys
            assert cur_task.startswith("[Осмотр]\n")
            cur_payload = json.loads(cur_task.split("\n", 1)[1])
            assert set(cur_payload.keys()) == {"artifact", "others"}
            assert cur_payload["artifact"]["tags"] == ["host"]
            assert len(cur_payload["others"]) == 1
            assert set(cur_payload["others"][0].keys()) == {"server-name", "tags", "short-desc"}
            assert cur_payload["others"][0]["server-name"] == "Кафе Тверская 12"

            # Verify exact curator tools: QA, confirmation, deny (QA has single field `question`!)
            cur_tools_by_name = {t["function"]["name"]: t for t in cur_snap.tools}
            assert list(cur_tools_by_name.keys()) == ["QA", "confirmation", "deny"]
            qa_params = cur_tools_by_name["QA"]["function"]["parameters"]
            assert list(qa_params["properties"].keys()) == ["question"]
            assert qa_params["required"] == ["question"]
            assert qa_params["additionalProperties"] is False

            # Strict curator isolation: ZERO SSH creds/IP, ZERO inspector raw readings, ZERO inspector thinking,
            # ZERO neighbor full descriptions!
            for forbidden in (
                "192.0.2.50",
                "Intel Xeon E5-2680",
                "INSPECTOR-THINKING-CANARY",
                "INSPECTOR-THINKING-SUBMIT-CANARY",
                "FULL-NEIGHBOR-CANARY",
                "TAG-FULL-NEIGHBOR-CANARY",
            ):
                assert forbidden not in cur_body

            # Secret SSH key NEVER appears in ModelInput, HTTP JSON, JournalStore, or checkpoints!
            key_lines = [line.strip() for line in raw_key.splitlines() if len(line.strip()) >= 12]
            assert_no_secret_leak(
                [raw_key, *key_lines[:2]],
                snapshots=client.snapshots,
                journal=journal,
                session_id=sid,
                checkpointer=runner.checkpointer,
            )

            # Verify U02 JournalStore persisted exact prompt_hash for BOTH roles!
            started = journal.list_events(scope_kind="session", scope_id=sid, kind="model.started")
            finished = journal.list_events(scope_kind="session", scope_id=sid, kind="model.finished")
            assert len(started) == 3
            assert len(finished) == 3
            for ev in (*started, *finished):
                if ev.role == "inspector":
                    assert ev.payload["prompt_hash"] == insp_tmpl.version_hash
                elif ev.role == "curator":
                    assert ev.payload["prompt_hash"] == cur_tmpl.version_hash
                else:  # pragma: no cover
                    raise AssertionError(f"Unexpected role in add session: {ev.role!r}")

            # Card is waiting; zero host writes!
            snap = await mgr.get_snapshot(sid)
            assert snap.pending is not None and snap.pending.kind == "card"
            assert len(host.write_operations) == 0
        finally:
            await mgr.shutdown()
            engine.dispose()

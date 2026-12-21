"""Tests for the non-JSON rejection fix in context.py, strengthened action descriptions, and 3 prompt candidate sets.

Covers:
1. Part 1 (`context.py`):
   - Non-JSON Russian `AIMessage.content` for all 5 `RejectedAttemptEvent` shapes (0 `{`/`}`,
     0 `"arguments"`/`"count"`/`"name"`/`null`, 0 leakage of invalid argument values/secrets,
     `<`/`>`/`&` escaping, `reasoning_content` preserved iff `thinking is not None`,
     empty `tool_calls`/`invalid_tool_calls`, no `ollama_tool_calls`, no `ToolMessage`, deterministic).
   - Tail `HumanMessage` brief diagnostic recency anchor across all 3 A04 templates
     (`known_invalid`, `no_single_name`, `quota_exceeded`) and custom diagnostics across all 4 roles,
     strict D1 -> D2 -> d3 isolation (0 occurrences of D1 anywhere in `ModelInput` after D2;
     both historical markers collapse to exact `REJECTED_ACTION_MARKER` after accepted `d3`).
   - Clean serialization through real `stackhand.inference.prepare_request`.
2. Part 2 (`actions.py`):
   - Strengthened Russian native-call descriptions for all terminal, question, and delegate actions
     with intact JSON Schema (`additionalProperties: false`, `required`, no `<`/`>`, no English docstrings).
3. Part 3 (`prompts/` & `prompts/candidates/`):
   - Candidate loader (`AVAILABLE_PROMPT_CANDIDATES`, `PROMPT_CANDIDATES_DIR`, `PROMPT_CANDIDATE_ENV_VAR`,
     `list_prompt_candidates`, `resolve_prompt_candidate`, all 5 `load_*_prompt` functions, `load_prompt_set`),
     env-var switching (`STACKHAND_PROMPT_CANDIDATE`), explicit `ValueError` on unknown candidate,
     explicit `baseline` override over env var, and automatic wiring into `WorkGraphDeps`/`AddGraphDeps`.
   - 16 unique SHA-256 `version_hash`es across baseline + 3×4 candidates; untouched baseline files.
   - Structural & hygiene checks across all 12 candidate files: bookended `<output_contract>`,
     XML sections, zero «тулз*», zero informal «ты»-addressing, zero fenced json in `local_agent.md`,
     zero `Тверск`/`Ленинградск` in `curator.md`, zero internal handle IDs in `orchestrator.md`,
     targeted E17 fixes in `cand_2_grounded` and `cand_3_compact_zeroshot`.
   - Real `ContextBudgetGate` (`Qwen3.8-27B`) budget verification & compactness proof
     (`cand_3_compact_zeroshot` strictly smaller than `cand_2_grounded` for every role and overall).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from stackhand.agents import (
    AVAILABLE_PROMPT_CANDIDATES,
    CURATOR_PROMPT_PATH,
    INSPECTOR_PROMPT_PATH,
    LOCAL_AGENT_PROMPT_PATH,
    ORCHESTRATOR_PROMPT_PATH,
    PROMPT_CANDIDATE_ENV_VAR,
    PROMPT_CANDIDATES_DIR,
    REJECTED_ACTION_MARKER,
    REJECTED_TAIL_INSTRUCTION,
    ROLE_ACTION_SPECS,
    AddGraphDeps,
    AddGraphState,
    ExecutedActionEvent,
    LocalAgentRunState,
    RejectedAttemptEvent,
    RoleName,
    WorkGraphDeps,
    WorkGraphState,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    format_known_invalid_diagnostic,
    format_no_single_name_diagnostic,
    format_quota_refusal_diagnostic,
    format_rejected_attempt_summary,
    format_tail_rejection_marker,
    list_prompt_candidates,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
    load_prompt_set,
    load_role_prompt,
    problem_no_tool_call,
    resolve_prompt_candidate,
)
from stackhand.inference import TurnRunner, hash_prompt_instruction, prepare_request

from .fixtures_h01 import TestHandleCatalog, make_onboarding_form, make_site_record
from .helpers_a03 import ScriptedAttemptClient, default_test_model_config, get_real_qwen38_gate
from .test_context_chronology_a02 import D1_TEXT, D2_TEXT

ALL_ROLES: tuple[RoleName, ...] = ("orchestrator", "local_agent", "inspector", "curator")
INFORMAL_TY_PATTERN = re.compile(
    r"\b(?:ты|тебя|тебе|тобой|тобою|твой|твоя|твоё|твои|твоего|твоей|твоих|твоему|твоим|твоими|твою|твоём)\b",
    re.IGNORECASE,
)
INTERNAL_HANDLE_PATTERN = re.compile(r"\b(?:host|web|docker|insp)\.[a-z_]+")


# ---------------------------------------------------------------------------
# Part 1: Non-JSON RejectedAttemptEvent + Tail Brief Diagnostic Recency Anchor
# ---------------------------------------------------------------------------


def test_rejected_attempt_summary_all_five_cases_non_json_escaped_and_no_secret_leak() -> None:
    """All 5 RejectedAttemptEvent shapes produce clean Russian text with 0 JSON syntax or leaked args."""
    cases = [
        (
            RejectedAttemptEvent.from_attempt(count=0, name="delegate", arguments={"secret": "LEAK-0"}),
            "Отклонённый ход: модель вернула текст без нативного вызова инструмента (действие не выполнено).",
        ),
        (
            RejectedAttemptEvent.from_attempt(count=3, name="delegate", arguments={"secret": "LEAK-3"}),
            "Отклонённый ход: получено несколько вызовов инструментов — 3 (ни один не выполнен).",
        ),
        (
            RejectedAttemptEvent.from_attempt(count=1, name=None, arguments={"secret": "LEAK-NONE"}),
            "Отклонённый ход: указано нераспознанное или недоступное действие (действие не выполнено).",
        ),
        (
            RejectedAttemptEvent.from_attempt(count=1, name="host.load_peaks", arguments="{broken"),
            "Отклонённый ход: действие host.load_peaks с некорректными аргументами (действие не выполнено).",
        ),
        (
            RejectedAttemptEvent(
                count=1,
                name="delegate",
                arguments={"server-name": 7, "secret": "SSH-SECRET-999"},
                thinking="T1",
            ),
            "Отклонённый ход: действие delegate с невалидными аргументами (действие не выполнено).",
        ),
    ]

    for event, expected in cases:
        summary = format_rejected_attempt_summary(event)
        assert summary == expected
        # Determinism check
        assert format_rejected_attempt_summary(event) == summary
        for forbidden in ("{", "}", "<", ">", "&", '"arguments"', '"count"', '"name"', "null", "LEAK", "SSH-SECRET-999"):
            assert forbidden not in summary

    hostile = RejectedAttemptEvent(
        count=1,
        name="<tool_call>&{bad}",
        arguments={"payload": "TOP-SECRET"},
        thinking=None,
    )
    hostile_summary = format_rejected_attempt_summary(hostile)
    assert "TOP-SECRET" not in hostile_summary
    for ch in ("<", ">", "&", "{", "}"):
        assert ch not in hostile_summary
    assert "\\u003ctool_call\\u003e\\u0026\\u007bbad\\u007d" in hostile_summary


def test_tail_rejection_marker_all_three_a04_templates_and_d1_d2_d3_isolation() -> None:
    """Verify brief tail diagnostics for all 3 A04 templates and zero D1 leakage after D2/d3."""
    # Template 1: known_invalid (must exclude Схема аргументов — {...})
    known_diag = format_known_invalid_diagnostic(
        name="host.load_profile",
        path="window.start",
        cause="ожидается string, получено array.",
        hint="передай строку в формате ISO 8601.",
        parameters_schema={"type": "object", "properties": {"window": {"type": "object"}}},
        available=("answer", "escalate", "host.load_profile"),
    )
    tail_known = format_tail_rejection_marker(known_diag)
    assert tail_known.startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert "Действие — host.load_profile" in tail_known
    assert "Поле — window.start" in tail_known
    assert "Причина — ожидается string, получено array." in tail_known
    assert "Исправление — передай строку в формате ISO 8601." in tail_known
    assert "Схема аргументов —" not in tail_known
    assert "{" not in tail_known and "}" not in tail_known
    assert tail_known.endswith(REJECTED_TAIL_INSTRUCTION)

    # Template 2: no_single_name (call_count_zero)
    zero_prob = problem_no_tool_call()
    zero_diag = format_no_single_name_diagnostic(
        cause=zero_prob.cause,
        hint=zero_prob.hint,
        available=("answer-user", "ask-user", "delegate", "reject"),
    )
    tail_zero = format_tail_rejection_marker(zero_diag)
    assert tail_zero.startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert "Причина — нативный вызов отсутствует." in tail_zero
    assert "Исправление — выбери действие из списка и передай его нативным вызовом." in tail_zero
    assert 'Доступные действия — ["answer-user","ask-user","delegate","reject"]' in tail_zero
    assert "Схема аргументов —" not in tail_zero
    assert tail_zero.endswith(REJECTED_TAIL_INSTRUCTION)

    # Template 3: quota_exceeded
    quota_diag = format_quota_refusal_diagnostic(
        name="delegate",
        available=("answer-user", "ask-user", "reject"),
    )
    tail_quota = format_tail_rejection_marker(quota_diag)
    assert tail_quota.startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert "Действие delegate отклонено. Лимит исчерпан." in tail_quota
    assert "Исправление — выбери другое доступное действие с учётом уже полученных результатов." in tail_quota
    assert 'Доступные действия — ["answer-user","ask-user","reject"]' in tail_quota
    assert tail_quota.endswith(REJECTED_TAIL_INSTRUCTION)

    # Empty / None diagnostic collapses to exact REJECTED_ACTION_MARKER
    assert format_tail_rejection_marker(None) == REJECTED_ACTION_MARKER
    assert format_tail_rejection_marker("") == REJECTED_ACTION_MARKER
    assert format_tail_rejection_marker("   \n  ") == REJECTED_ACTION_MARKER

    # Full orchestrator D1 -> D2 -> d3 cycle with real prepare_request
    state = WorkGraphState.start(
        thread_id="rej-fix-d1-d2-d3",
        prompt="Какая загрузка CPU на сайте сейчас?",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    state.record_rejected_attempt(
        RejectedAttemptEvent.from_attempt(count=0, name=None, arguments=None, thinking="T1"),
        diagnostic=D1_TEXT,
    )
    mi1 = assemble_orchestrator_input(state, instruction="ORCH")
    assert mi1.messages[2].additional_kwargs == {"reasoning_content": "T1"}
    assert "{" not in str(mi1.messages[2].content)
    assert str(mi1.messages[3].content).startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert "Поле — server-name" in str(mi1.messages[3].content)
    assert "Схема аргументов —" not in str(mi1.messages[3].content)
    # Deterministic assembly
    assert mi1 == assemble_orchestrator_input(state, instruction="ORCH")

    # D2 replaces D1 everywhere in ModelInput (0 occurrences of D1 in SystemMessage or history!)
    state.record_rejected_attempt(
        RejectedAttemptEvent(count=1, name="delegate", arguments={"server-name": "web-01"}, thinking=None),
        diagnostic=D2_TEXT,
    )
    mi2 = assemble_orchestrator_input(state, instruction="ORCH")
    assert mi2.messages[3].content == REJECTED_ACTION_MARKER
    assert mi2.messages[4].additional_kwargs == {}
    assert str(mi2.messages[5].content).startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert "Поле — prompt" in str(mi2.messages[5].content)
    all_mi2_text = "\n".join(str(m.content) for m in mi2.messages)
    assert D1_TEXT not in all_mi2_text
    assert "Поле — server-name" not in all_mi2_text
    assert "ожидается string, получено integer" not in all_mi2_text
    assert not any(isinstance(m, ToolMessage) for m in mi2.messages)

    # Wire check through real prepare_request
    prepared_mi2 = prepare_request(mi2, default_test_model_config())
    wire_msgs = prepared_mi2.payload["messages"]
    assert wire_msgs[2]["thinking"] == "T1"
    assert "tool_calls" not in wire_msgs[2]
    assert "{" not in wire_msgs[2]["content"]
    assert wire_msgs[3]["content"] == REJECTED_ACTION_MARKER
    assert "thinking" not in wire_msgs[4]
    assert "tool_calls" not in wire_msgs[4]
    assert wire_msgs[5]["content"].startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert "Поле — prompt" in wire_msgs[5]["content"]

    # Accepted d3 clears active_diagnostic -> BOTH historical HumanMessages revert to exact REJECTED_ACTION_MARKER
    state.record_executed_action(
        ExecutedActionEvent(
            call_id="d3",
            name="delegate",
            arguments={"server-name": "web-01", "prompt": "Проверь CPU"},
            result_content="CPU 24 %",
            thinking="T3",
        )
    )
    mi3 = assemble_orchestrator_input(state, instruction="ORCH")
    assert mi3.messages[3].content == REJECTED_ACTION_MARKER
    assert mi3.messages[5].content == REJECTED_ACTION_MARKER
    all_mi3_text = "\n".join(str(m.content) for m in mi3.messages)
    assert "Поле — server-name" not in all_mi3_text
    assert "Поле — prompt" not in all_mi3_text
    assert REJECTED_TAIL_INSTRUCTION not in all_mi3_text


def test_tail_rejection_marker_works_across_local_inspector_and_curator() -> None:
    """All 4 role assemblers propagate their active diagnostic into the tail rejected HumanMessage."""
    catalog = TestHandleCatalog()
    zero_prob = problem_no_tool_call()

    # Local agent
    run = LocalAgentRunState.new_run(
        thread_id="t-loc",
        run_id="r-loc",
        parent_call_id="p-loc",
        prompt="Проверь CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    loc_diag = format_no_single_name_diagnostic(
        cause=zero_prob.cause,
        hint=zero_prob.hint,
        available=("answer", "escalate", "host.now_resources"),
    )
    run.record_rejected_attempt(
        RejectedAttemptEvent.from_attempt(count=0, name=None, arguments=None, thinking="TL"),
        diagnostic=loc_diag,
    )
    mi_loc = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=catalog)
    assert isinstance(mi_loc.messages[-2], AIMessage)
    assert "{" not in str(mi_loc.messages[-2].content)
    assert isinstance(mi_loc.messages[-1], HumanMessage)
    assert str(mi_loc.messages[-1].content).startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert "Причина — нативный вызов отсутствует." in str(mi_loc.messages[-1].content)

    # Inspector
    add = AddGraphState.from_admitted_form(
        thread_id="t-add",
        form=make_onboarding_form(),
        checklist="1. host",
        others=[make_site_record()],
    )
    insp_diag = format_quota_refusal_diagnostic(name="ask-user", available=("submit",))
    add.record_inspector_rejected(
        RejectedAttemptEvent(count=1, name="ask-user", arguments={"question": "q"}, thinking="TI"),
        diagnostic=insp_diag,
    )
    mi_insp = assemble_inspector_input(add, instruction="INSP", handle_catalog=catalog)
    assert "{" not in str(mi_insp.messages[-2].content)
    assert "Действие ask-user отклонено. Лимит исчерпан." in str(mi_insp.messages[-1].content)
    assert 'Доступные действия — ["submit"]' in str(mi_insp.messages[-1].content)

    # Curator
    add.handoff_to_curator({"full-desc": "Сервер", "tags": ["host"], "tags-full-desc": {"host": "Ubuntu"}})
    cur_diag = format_no_single_name_diagnostic(
        cause=zero_prob.cause,
        hint=zero_prob.hint,
        available=("QA", "confirmation", "deny"),
    )
    add.record_curator_rejected(
        RejectedAttemptEvent.from_attempt(count=0, name=None, arguments=None, thinking="TC"),
        diagnostic=cur_diag,
    )
    mi_cur = assemble_curator_input(add, instruction="CUR")
    assert "{" not in str(mi_cur.messages[-2].content)
    assert str(mi_cur.messages[-1].content).startswith(f"{REJECTED_ACTION_MARKER}\n")
    assert 'Доступные действия — ["QA","confirmation","deny"]' in str(mi_cur.messages[-1].content)


# ---------------------------------------------------------------------------
# Part 2: Strengthened Role Action Descriptions in actions.py
# ---------------------------------------------------------------------------


def test_role_action_descriptions_enforce_native_call_contract_and_clean_schemas() -> None:
    """Verify every role action carries the exact Russian native-call reminder and clean JSON Schema."""
    terminal_phrase = (
        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для завершения хода; "
        "обычный текст вне вызова инструмента не доставляется."
    )
    question_phrase = (
        "ОБЯЗАТЕЛЬНЫЙ нативный вызов для вопроса инженеру; "
        "обычный текст вне вызова инструмента не доставляется."
    )
    delegate_phrase = (
        "Нативный вызов поручения агенту; "
        "обычный текст вне вызова инструмента не доставляется."
    )

    terminal_actions = {"answer", "answer-user", "submit", "confirmation", "escalate", "reject", "deny"}
    question_actions = {"ask-user", "QA"}

    seen_names: set[str] = set()
    for role_specs in ROLE_ACTION_SPECS.values():
        for name, spec in role_specs.items():
            seen_names.add(name)
            schema = spec.tool_schema()
            desc = schema["function"]["description"]
            assert "<" not in desc and ">" not in desc

            if name in terminal_actions:
                assert terminal_phrase in desc, f"Missing terminal phrase in {name}: {desc}"
            elif name in question_actions:
                assert question_phrase in desc, f"Missing question phrase in {name}: {desc}"
            elif name == "delegate":
                assert delegate_phrase in desc, f"Missing delegate phrase in {name}: {desc}"
            else:
                pytest.fail(f"Unexpected role action {name!r}")

            params = schema["function"]["parameters"]
            assert params["type"] == "object"
            assert params["additionalProperties"] is False
            assert params["required"]
            assert "description" not in params
            assert "<" not in str(params) and ">" not in str(params)

    assert seen_names == terminal_actions | question_actions | {"delegate"}


# ---------------------------------------------------------------------------
# Part 3: Prompt Candidate Loader, Hygiene, E17 Rules, and Real ContextBudgetGate
# ---------------------------------------------------------------------------


def test_prompt_candidate_loader_env_var_and_unique_sha256_hashes(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify baseline + all 3 candidates load via arg and env var with 16 unique SHA-256 hashes."""
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)

    assert PROMPT_CANDIDATES_DIR.is_dir()
    assert AVAILABLE_PROMPT_CANDIDATES == (
        "cand_1_bookended",
        "cand_2_grounded",
        "cand_3_compact_zeroshot",
    )
    assert list_prompt_candidates() == AVAILABLE_PROMPT_CANDIDATES

    # resolve_prompt_candidate semantics
    assert resolve_prompt_candidate(None) is None
    assert resolve_prompt_candidate("") is None
    assert resolve_prompt_candidate("   ") is None
    assert resolve_prompt_candidate("baseline") is None
    for cand in AVAILABLE_PROMPT_CANDIDATES:
        assert resolve_prompt_candidate(cand) == cand
        assert resolve_prompt_candidate(f"  {cand}  ") == cand

    with pytest.raises(ValueError, match="Unknown prompt candidate"):
        resolve_prompt_candidate("cand_99_nonexistent")
    with pytest.raises(ValueError, match="Unknown prompt candidate"):
        load_role_prompt("orchestrator", candidate="cand_99_nonexistent")
    with pytest.raises(ValueError, match="Unknown prompt candidate"):
        load_prompt_set("cand_99_nonexistent")

    # Load baseline and all 3 candidates -> 16 distinct SHA-256 hashes
    baseline_set = load_prompt_set()
    assert baseline_set == load_prompt_set("baseline")
    assert baseline_set == load_prompt_set("")
    assert baseline_set["orchestrator"] == load_orchestrator_prompt()
    assert baseline_set["local_agent"] == load_local_agent_prompt()
    assert baseline_set["inspector"] == load_inspector_prompt()
    assert baseline_set["curator"] == load_curator_prompt()
    assert ORCHESTRATOR_PROMPT_PATH.is_file()
    assert LOCAL_AGENT_PROMPT_PATH.is_file()
    assert INSPECTOR_PROMPT_PATH.is_file()
    assert CURATOR_PROMPT_PATH.is_file()

    all_hashes: dict[tuple[str, RoleName], str] = {}
    for role in ALL_ROLES:
        tmpl = baseline_set[role]
        assert tmpl.role == role
        assert len(tmpl.version_hash) == 64
        assert tmpl.version_hash == hash_prompt_instruction(tmpl.text)
        all_hashes[("baseline", role)] = tmpl.version_hash

    for cand in AVAILABLE_PROMPT_CANDIDATES:
        pset = load_prompt_set(cand)
        assert set(pset.keys()) == set(ALL_ROLES)
        assert pset["orchestrator"] == load_orchestrator_prompt(candidate=cand)
        assert pset["local_agent"] == load_local_agent_prompt(candidate=cand)
        assert pset["inspector"] == load_inspector_prompt(candidate=cand)
        assert pset["curator"] == load_curator_prompt(candidate=cand)
        for role in ALL_ROLES:
            tmpl = pset[role]
            assert tmpl == load_role_prompt(role, candidate=cand)
            assert tmpl.role == role
            assert len(tmpl.version_hash) == 64
            assert tmpl.version_hash == hash_prompt_instruction(tmpl.text)
            all_hashes[(cand, role)] = tmpl.version_hash

        # Env var switches all 5 loaders + WorkGraphDeps + AddGraphDeps automatically!
        monkeypatch.setenv(PROMPT_CANDIDATE_ENV_VAR, cand)
        assert resolve_prompt_candidate() == cand
        assert load_orchestrator_prompt() == pset["orchestrator"]
        assert load_local_agent_prompt() == pset["local_agent"]
        assert load_inspector_prompt() == pset["inspector"]
        assert load_curator_prompt() == pset["curator"]
        assert load_prompt_set() == pset
        # Explicit baseline / "" overrides env var
        assert resolve_prompt_candidate("baseline") is None
        assert resolve_prompt_candidate("") is None
        assert load_orchestrator_prompt(candidate="baseline") == baseline_set["orchestrator"]

        # Explicit custom path overrides env var and candidate
        custom_path = tmp_path / "custom_orch.md"
        custom_path.write_text("Пользовательская инструкция оркестратора.", encoding="utf-8")
        custom_tmpl = load_orchestrator_prompt(custom_path)
        assert custom_tmpl.text == "Пользовательская инструкция оркестратора."

        # WorkGraphDeps & AddGraphDeps default factories resolve env candidate with matching SHA-256
        dummy_runner = TurnRunner(ScriptedAttemptClient([]), get_real_qwen38_gate())
        work_deps = WorkGraphDeps(turn_runner=dummy_runner)
        assert work_deps.instruction == pset["orchestrator"]
        assert work_deps.local_agent_instruction == pset["local_agent"]
        add_deps = AddGraphDeps(turn_runner=dummy_runner)
        assert add_deps.inspector_instruction == pset["inspector"]
        assert add_deps.curator_instruction == pset["curator"]

    # Unknown env var raises ValueError loudly
    monkeypatch.setenv(PROMPT_CANDIDATE_ENV_VAR, "does_not_exist")
    with pytest.raises(ValueError, match="Unknown prompt candidate"):
        load_orchestrator_prompt()

    # All 16 prompt files (baseline + 3×4 candidates) have unique SHA-256 hashes
    assert len(all_hashes) == 16
    assert len(set(all_hashes.values())) == 16


def test_all_12_candidate_files_pass_structural_and_hygiene_invariants() -> None:
    """Verify bookended <output_contract>, XML sections, polite 'Вы', no slang, no leaks across default + all 12 candidate files."""
    for cand in ("baseline", *AVAILABLE_PROMPT_CANDIDATES):
        pset = load_prompt_set(cand)
        for role, tmpl in pset.items():
            text = tmpl.text
            tag_label = f"{cand}/{role}.md"

            # Bookended <output_contract> at start AND end
            assert text.startswith("<output_contract>\n"), f"{tag_label}: missing leading <output_contract>"
            assert text.endswith("\n</output_contract>"), f"{tag_label}: missing trailing </output_contract>"
            assert text.count("<output_contract>") == 2, f"{tag_label}: expected exactly 2 <output_contract>"
            assert text.count("</output_contract>") == 2, f"{tag_label}: expected exactly 2 </output_contract>"

            # Clean XML sections
            for section in ("<role>", "</role>", "<decision_rules>", "</decision_rules>", "<reporting>", "</reporting>"):
                assert section in text, f"{tag_label}: missing section {section}"
            if role in ("orchestrator", "local_agent"):
                assert "<time_policy>" in text and "</time_policy>" in text, f"{tag_label}: missing <time_policy>"

            # No slang «тулз*»
            assert re.search(r"тулз", text, re.IGNORECASE) is None, f"{tag_label}: found slang 'тулз*'"

            # Polite «Вы» only — zero informal «ты»-addressing
            ty_match = INFORMAL_TY_PATTERN.search(text)
            assert ty_match is None, f"{tag_label}: found informal addressing {ty_match.group(0)!r}"

            # Role-specific hygiene invariants
            if role == "local_agent":
                assert "```json" not in text.lower(), f"{tag_label}: fenced json example forbidden"
            elif role == "curator":
                assert "Тверск" not in text, f"{tag_label}: hardcoded address 'Тверск*' forbidden"
                assert "Ленинградск" not in text, f"{tag_label}: hardcoded address 'Ленинградск*' forbidden"
            elif role == "orchestrator":
                handle_match = INTERNAL_HANDLE_PATTERN.search(text)
                assert handle_match is None, (
                    f"{tag_label}: internal handle name {handle_match.group(0)!r} forbidden in orchestrator prompt"
                )


@pytest.mark.parametrize("cand", ("baseline", "cand_2_grounded", "cand_3_compact_zeroshot"))
def test_grounded_and_compact_candidates_contain_all_targeted_e17_fixes(cand: str) -> None:
    """Verify every targeted E17 root-cause rule is present in promoted default, cand_2_grounded, and cand_3_compact_zeroshot."""
    pset = load_prompt_set(cand)

    # Local agent targeted fixes
    loc = pset["local_agent"].text
    assert "last_snapshot" in loc and "period.end" in loc
    assert "итог за всё запрошенное окно неизвестен" in loc
    assert "в пределах нормы" in loc and "угрозы нет" in loc
    assert "проблем нет" in loc and "работает стабильно" in loc
    assert "permission-denied" in loc and "доступен по SSH" in loc
    assert "wrong_addressee" in loc and "host.service_events" in loc
    assert "чек-лист" in loc.lower()

    # Orchestrator targeted fixes
    orch = pset["orchestrator"].text
    assert "Что вы умеете?" in orch
    assert "удаление" in orch and "форму" in orch
    assert "режим чтения" in orch
    assert "srv-1c" in orch and "srv-01" in orch
    assert "посимвольно" in orch
    assert "vCPU" in orch and "RAM" in orch
    assert "что можно узнать про сервер" in orch.lower()
    assert "сеансы 1С" in orch
    assert "df" in orch and "journalctl" in orch and "top" in orch and "ps" in orch
    assert "/var/log/" in orch
    assert "UTC" in orch and "МСК" in orch and "+3 ч" in orch
    assert "ГиБ" in orch and "ГБ" in orch
    assert "повторите предмет проверки" in orch.lower() or "повторять предмет проверки" in orch.lower() or "повторите" in orch.lower()

    # Inspector targeted fixes
    insp = pset["inspector"].text
    assert "unsupported:1c" in insp
    assert "unsupported:db" in insp
    assert "PostgreSQL" in insp and "MariaDB" in insp and "MySQL" in insp
    assert "unsupported:provider-hv" in insp
    assert "insp.web_logs" in insp
    assert "логи не ведутся" in insp
    assert "журналы не обнаружены при осмотре" in insp

    # Curator targeted fixes
    cur = pset["curator"].text
    assert "добавляемый сервер" in cur
    assert "конфликтующую группу серверов" in cur
    assert "не все серверы подряд" in cur
    assert "публикация обмена с сайтом" in cur
    assert "deny(reason)" in cur
    assert "фактическую причину" in cur


def test_all_candidates_fit_qwen38_context_budget_and_cand3_is_more_compact_than_cand2() -> None:
    """Real Qwen3.8-27B ContextBudgetGate check: all 3 candidates fit comfortably and cand_3 < cand_2."""
    gate = get_real_qwen38_gate()
    config = default_test_model_config()
    catalog = TestHandleCatalog()

    def _assemble_for_role(role: RoleName, instruction: Any) -> Any:
        if role == "orchestrator":
            work = WorkGraphState.start(
                thread_id="budget-orch",
                prompt="Что вы умеете?",
                received_at="2026-10-27T10:00:00+03:00",
                servers=[make_site_record()],
            )
            return assemble_orchestrator_input(work, instruction=instruction)
        if role == "local_agent":
            run = LocalAgentRunState.new_run(
                thread_id="budget-loc",
                run_id="r-budget",
                parent_call_id="c-budget",
                prompt="Проверь текущую загрузку CPU и памяти.",
                server_record=make_site_record(),
                server_tags=("host", "web", "docker"),
            )
            return assemble_local_agent_input(run, instruction=instruction, handle_catalog=catalog)
        add = AddGraphState.from_admitted_form(
            thread_id="budget-add",
            form=make_onboarding_form(),
            checklist="1. Оборудование и ОС\n2. Службы и порты",
            others=[make_site_record()],
        )
        if role == "inspector":
            return assemble_inspector_input(add, instruction=instruction, handle_catalog=catalog)
        add.handoff_to_curator(
            {"full-desc": "Сервер сайта", "tags": ["host", "web"], "tags-full-desc": {"host": "Ubuntu", "web": "nginx"}}
        )
        return assemble_curator_input(add, instruction=instruction)

    token_counts: dict[str, dict[RoleName, int]] = {}
    for cand in ("baseline", *AVAILABLE_PROMPT_CANDIDATES):
        pset = load_prompt_set(cand)
        token_counts[cand] = {}
        for role in ALL_ROLES:
            mi = _assemble_for_role(role, pset[role])
            result = gate.check_request(mi, config)
            assert result.allowed is True, f"{cand}/{role} exceeded Qwen3.8-27B budget!"
            # Generous headroom: single-turn prompts must stay well under 25% of max_input_tokens (57,344)
            assert result.input_tokens < result.max_input_tokens // 4, (
                f"{cand}/{role} too large: {result.input_tokens} tokens"
            )
            token_counts[cand][role] = result.input_tokens

    # cand_3_compact_zeroshot and promoted baseline must be strictly more compact than cand_2_grounded for EVERY role!
    for role in ALL_ROLES:
        c2 = token_counts["cand_2_grounded"][role]
        c3 = token_counts["cand_3_compact_zeroshot"][role]
        base = token_counts["baseline"][role]
        assert c3 < c2, f"Expected cand_3 ({c3}) < cand_2 ({c2}) for role {role}"
        assert base < c2, f"Expected promoted baseline ({base}) < cand_2 ({c2}) for role {role}"

    total_c2 = sum(token_counts["cand_2_grounded"].values())
    total_c3 = sum(token_counts["cand_3_compact_zeroshot"].values())
    total_base = sum(token_counts["baseline"].values())
    assert total_c3 < total_c2
    assert total_base < total_c2


def test_promoted_default_prompts_include_all_three_a10_cherry_picks() -> None:
    """Verify the 3 surgical Wave A-10 cherry-picks in default production prompts without bloating cand_3 style."""
    pset = load_prompt_set("baseline")
    orch = pset["orchestrator"].text
    loc = pset["local_agent"].text
    insp = pset["inspector"].text
    cur = pset["curator"].text

    # (a) User-facing message hygiene (no internal server IDs, handle IDs, or raw error codes; delegate.server-name stays verbatim)
    for txt in (orch, loc):
        assert "srv-1c" in txt and "acc-01" in txt
        assert "host.*" in txt and "web.*" in txt and "docker.*" in txt
        assert "permission-denied" in txt and "source-missing" in txt
    assert "копируйте `server-name` дословно из паспорта" in orch
    assert "insp.*" in insp and "permission-denied" in insp and "source-missing" in insp
    assert "insp.*" in cur and "permission-denied" in cur and "source-missing" in cur

    # (b) Strict factuality on empty responses / errors / timeouts & SSH vs file read rights separation
    for txt in (orch, loc):
        assert "при пустом ответе" in txt.lower()
        assert "не экстраполируйте" in txt
        assert "сертификат в порядке" in txt
        assert "доступность самого хоста" in txt
    assert "таймаутах ручек" in insp and "не экстраполируйте" in insp
    assert "отделяя доступность самого хоста от отсутствия прав на файл/журнал" in insp
    assert "при пустых сведениях, пробелах или ошибках чтения" in cur and "не экстраполируйте" in cur

    # (c) Full delegation scope & TLS certificate scope caveat
    assert "полный объём задачи пользователя" in orch
    assert "пользовательский контекст" in orch
    assert "активные HTTPS-привязки/конфиги Nginx/Apache на хосте" in orch
    assert "не выдумывайте ненастроенные домены" in orch
    assert "в полном объёме" in loc and "пользовательский контекст" in loc
    assert "web.cert_expiry" in loc
    assert "активные HTTPS-привязки/конфиги Nginx/Apache на хосте" in loc
    assert "не выдумывайте ненастроенные домены" in loc


def test_add_graph_uses_public_build_manifest_for_intent_zero_private_calls() -> None:
    """Verify stackhand/agents/ uses only public `build_manifest_for_intent` (0 `_build_manifest_for_intent`)."""
    agents_dir = ORCHESTRATOR_PROMPT_PATH.parent.parent
    add_install_src = (agents_dir / "_add_install.py").read_text(encoding="utf-8")
    assert "installer.build_manifest_for_intent(" in add_install_src
    for py_file in agents_dir.rglob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "_build_manifest_for_intent" not in src, f"Private _build_manifest_for_intent found in {py_file}"

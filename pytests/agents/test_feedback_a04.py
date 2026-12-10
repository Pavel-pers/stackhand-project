"""A04 tests: Verbatim comparison of all 5 canonical diagnostic texts, empty available=[], and zero leakage.

Covers A-02 check table row 5 and Invariant 3.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from stackhand.agents import (
    AddGraphState,
    InspectorArtifact,
    LocalAgentRunState,
    WorkGraphState,
    build_tools,
    dispatch_turn,
    format_diagnostic,
    format_known_invalid_diagnostic,
    format_no_single_name_diagnostic,
    format_quota_refusal_diagnostic,
    problem_no_tool_call,
)
from stackhand.handles import available as real_handles_available
from stackhand.inference import Reply, decode_ollama_reply

from .fixtures_h01 import make_onboarding_form, make_site_record

# ---------------------------------------------------------------------------
# All 5 Verbatim Canon Reference Texts
# (4 from docs/canon/design/validation-feedback.md + D2 from docs/canon/design/context-assembly.md)
# ---------------------------------------------------------------------------

CANON_EX1_DELEGATE_TYPE = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Действие — delegate\n"
    "Поле — server-name\n"
    "Причина — ожидается string, получено integer.\n"
    "Исправление — передай значение указанного типа по схеме.\n"
    'Схема аргументов — {"additionalProperties":false,"properties":{"prompt":{"type":"string"},'
    '"server-name":{"type":"string"}},"required":["server-name","prompt"],"type":"object"}\n'
    'Доступные действия — ["answer-user","ask-user","delegate","reject"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)

CANON_EX2_TWO_CALLS = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Причина — получено вызовов — 2.\n"
    "Исправление — выбери одну операцию и передай её отдельно.\n"
    'Доступные действия — ["answer-user","ask-user","delegate","reject"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)

CANON_EX3_QUOTA_EXCEEDED = (
    "Действие host.now_resources отклонено. Лимит исчерпан.\n"
    "Исправление — выбери другое доступное действие с учётом уже полученных результатов.\n"
    'Доступные действия — ["answer","escalate"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)

CANON_EX4_LOAD_PROFILE_WINDOW_START = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Действие — host.load_profile\n"
    "Поле — window.start\n"
    "Причина — ожидается string, получено array.\n"
    "Исправление — передай значение указанного типа по схеме.\n"
    'Схема аргументов — {"additionalProperties":false,"properties":{"resource":{"enum":["cpu","mem",'
    '"gpu","disk_io"],"type":"string"},"step":{"enum":["hour","day"],"type":"string"},"window":{'
    '"additionalProperties":false,"properties":{"end":{"format":"date-time","type":"string"},"start":'
    '{"format":"date-time","type":"string"}},"required":["start","end"],"type":"object"}},"required":'
    '["resource","window","step"],"type":"object"}\n'
    'Доступные действия — ["answer","escalate","host.auth_events","host.backup_files",'
    '"host.dir_sizes","host.load_peaks","host.load_profile","host.log_errors","host.log_excerpt",'
    '"host.now_inventory","host.now_resources","host.path_size","host.process_top",'
    '"host.sched_jobs","host.service_events","host.ssh_access","host.volumes_usage"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)

CANON_EX5_D2_DELEGATE_MISSING_PROMPT = (
    "Предыдущий ход отклонён. Действие не исполнено.\n"
    "Действие — delegate\n"
    "Поле — prompt\n"
    "Причина — отсутствует обязательное поле.\n"
    "Исправление — добавь поле по схеме, используя данные текущей задачи.\n"
    'Схема аргументов — {"additionalProperties":false,"properties":{"prompt":{"type":"string"},'
    '"server-name":{"type":"string"}},"required":["server-name","prompt"],"type":"object"}\n'
    'Доступные действия — ["answer-user","ask-user","delegate","reject"]\n'
    "Сохрани цель текущей задачи и уже полученные факты. Выбери одно доступное действие. "
    "Верни только один нативный вызов без сопроводительного текста."
)


def _ollama_reply(tool_calls: list[Any], *, thinking: str | None = None) -> Reply:
    msg: dict[str, Any] = {"role": "assistant", "content": "", "tool_calls": tool_calls}
    if thinking is not None:
        msg["thinking"] = thinking
    return Reply(
        message=decode_ollama_reply(
            {
                "model": "stackhand-qwen38-27b:q8",
                "done": True,
                "done_reason": "stop",
                "message": msg,
            }
        ),
        elapsed_ns=12_000,
    )


def _orch_test_tools() -> list[dict[str, Any]]:
    """Exact orchestrator test tool snapshot from validation-feedback.md / context-assembly.md."""
    base = list(build_tools("orchestrator"))
    # Replace delegate parameters with the exact schema from validation-feedback.md line 141
    for item in base:
        if item["function"]["name"] == "delegate":
            item["function"]["parameters"] = {
                "type": "object",
                "properties": {
                    "server-name": {"type": "string"},
                    "prompt": {"type": "string"},
                },
                "required": ["server-name", "prompt"],
                "additionalProperties": False,
            }
    return base


def _local_host_test_tools() -> list[dict[str, Any]]:
    """Host-only local agent tools with the exact load_profile schema from validation-feedback.md line 175."""
    base = list(build_tools("local_agent", tags=("host",), handle_catalog=real_handles_available))
    for item in base:
        if item["function"]["name"] == "host.load_profile":
            item["function"]["parameters"] = {
                "type": "object",
                "properties": {
                    "resource": {"type": "string", "enum": ["cpu", "mem", "gpu", "disk_io"]},
                    "window": {
                        "type": "object",
                        "properties": {
                            "start": {"type": "string", "format": "date-time"},
                            "end": {"type": "string", "format": "date-time"},
                        },
                        "required": ["start", "end"],
                        "additionalProperties": False,
                    },
                    "step": {"type": "string", "enum": ["hour", "day"]},
                },
                "required": ["resource", "window", "step"],
                "additionalProperties": False,
            }
    return base


def test_row5_all_five_verbatim_canon_examples() -> None:
    """Row 5: all 4 validation-feedback.md examples + D2 from context-assembly.md match char-for-char."""
    orch_tools = _orch_test_tools()
    local_tools = _local_host_test_tools()

    # Example 1: delegate server-name=7 (type integer instead of string) -> CANON_EX1_DELEGATE_TYPE
    w1 = WorkGraphState.start(
        thread_id="ex1",
        prompt="Какая загрузка CPU у сайта сейчас?",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    dec1 = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "d1",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": 7, "prompt": "Замерь CPU"},
                    },
                }
            ],
            thinking="T1",
        ),
        state=w1,
        tools=orch_tools,
    )
    assert dec1.kind == "retry"
    assert dec1.diagnostic == CANON_EX1_DELEGATE_TYPE
    assert w1.quotas.delegate_remaining == 14
    assert not dec1.diagnostic.endswith("\n")

    # Example 5 (D2 from context-assembly.md): delegate missing prompt -> CANON_EX5_D2_DELEGATE_MISSING_PROMPT
    dec5 = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "d2",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "web-01"},
                    },
                }
            ],
            thinking="T2",
        ),
        state=w1,
        tools=orch_tools,
    )
    assert dec5.kind == "retry"
    assert dec5.diagnostic == CANON_EX5_D2_DELEGATE_MISSING_PROMPT
    assert w1.quotas.delegate_remaining == 13
    assert w1.active_diagnostic == CANON_EX5_D2_DELEGATE_MISSING_PROMPT

    # Example 2: two positions (even with identical ID) -> CANON_EX2_TWO_CALLS
    w2 = WorkGraphState.start(
        thread_id="ex2",
        prompt="Проверь сервер",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    dec2 = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "dup",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                    },
                },
                {
                    "id": "dup",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "NAME-SITE-A", "prompt": "MEM"},
                    },
                },
            ]
        ),
        state=w2,
        tools=orch_tools,
    )
    assert dec2.kind == "retry"
    assert dec2.diagnostic == CANON_EX2_TWO_CALLS
    assert w2.quotas.delegate_remaining == 15

    # Example 3: local_agent 0 reads left, tries host.now_resources -> CANON_EX3_QUOTA_EXCEEDED
    run3 = LocalAgentRunState.new_run(
        thread_id="ex3",
        run_id="run-3",
        parent_call_id="del-3",
        prompt="Проверь CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    run3.quotas.read_remaining = 0
    dec3 = dispatch_turn(
        _ollama_reply(
            [{"id": "r21", "function": {"name": "host.now_resources", "arguments": {}}}]
        ),
        state=run3,
        tools=local_tools,
    )
    assert dec3.kind == "retry"
    assert dec3.diagnostic == CANON_EX3_QUOTA_EXCEEDED

    # Example 4: host.load_profile window.start is array -> CANON_EX4_LOAD_PROFILE_WINDOW_START
    run4 = LocalAgentRunState.new_run(
        thread_id="ex4",
        run_id="run-4",
        parent_call_id="del-4",
        prompt="Почасовой профиль CPU за 27 октября 2026 UTC",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    dec4 = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "r1",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": ["2026-10-27T00:00:00Z"],
                                "end": "2026-10-28T00:00:00Z",
                            },
                            "step": "hour",
                        },
                    },
                }
            ]
        ),
        state=run4,
        tools=local_tools,
    )
    assert dec4.kind == "retry"
    assert run4.quotas.read_remaining == 19
    assert dec4.diagnostic == CANON_EX4_LOAD_PROFILE_WINDOW_START

    # Cross-check all 5 reference constants directly against docs/canon/ files on disk
    repo_root = Path(__file__).resolve().parents[2]
    vf_blocks = re.findall(
        r"```text\n(.*?)\n```",
        (repo_root / "docs/canon/design/validation-feedback.md").read_text("utf-8"),
        flags=re.DOTALL,
    )
    ca_blocks = re.findall(
        r"```text\n(.*?)\n```",
        (repo_root / "docs/canon/design/context-assembly.md").read_text("utf-8"),
        flags=re.DOTALL,
    )
    assert vf_blocks[3] == CANON_EX1_DELEGATE_TYPE
    assert vf_blocks[4] == CANON_EX2_TWO_CALLS
    assert vf_blocks[5] == CANON_EX3_QUOTA_EXCEEDED
    assert vf_blocks[6] == CANON_EX4_LOAD_PROFILE_WINDOW_START
    assert ca_blocks[1] == CANON_EX5_D2_DELEGATE_MISSING_PROMPT


def test_empty_available_override_all_three_templates() -> None:
    """When available == [], ALL 3 templates replace the hint line and footer line verbatim."""
    expected_known = (
        "Предыдущий ход отклонён. Действие не исполнено.\n"
        "Действие — delegate\n"
        "Поле — prompt\n"
        "Причина — отсутствует обязательное поле.\n"
        "Исправление — учитывай, что все квоты действий исчерпаны.\n"
        'Схема аргументов — {"type":"object"}\n'
        "Доступные действия — []\n"
        "Сохрани цель текущей задачи и уже полученные факты. Доступных для исполнения действий нет."
    )
    assert (
        format_known_invalid_diagnostic(
            name="delegate",
            path="prompt",
            cause="отсутствует обязательное поле.",
            hint="добавь поле по схеме, используя данные текущей задачи.",
            parameters_schema={"type": "object"},
            available=[],
        )
        == expected_known
    )

    expected_no_name = (
        "Предыдущий ход отклонён. Действие не исполнено.\n"
        "Причина — нативный вызов отсутствует.\n"
        "Исправление — учитывай, что все квоты действий исчерпаны.\n"
        "Доступные действия — []\n"
        "Сохрани цель текущей задачи и уже полученные факты. Доступных для исполнения действий нет."
    )
    assert (
        format_no_single_name_diagnostic(
            cause="нативный вызов отсутствует.",
            hint="выбери действие из списка и передай его нативным вызовом.",
            available=[],
        )
        == expected_no_name
    )
    assert (
        format_diagnostic(
            template="no_single_name",
            available=[],
            problem=problem_no_tool_call(),
        )
        == expected_no_name
    )

    expected_quota = (
        "Действие answer-user отклонено. Лимит исчерпан.\n"
        "Исправление — учитывай, что все квоты действий исчерпаны.\n"
        "Доступные действия — []\n"
        "Сохрани цель текущей задачи и уже полученные факты. Доступных для исполнения действий нет."
    )
    assert (
        format_quota_refusal_diagnostic(name="answer-user", available=[]) == expected_quota
    )


def test_no_leakage_of_values_extra_keys_exceptions_or_secrets() -> None:
    """Diagnostics never leak raw arg values, unknown extra keys, arbitrary map keys, thinking, or SSH keys."""
    secret_val = "SECRET-VALUE-999-BEGIN-PRIVATE-KEY"
    secret_key = "SUPER_SECRET_EXTRA_KEY_XYZ"
    secret_thinking = "SECRET-THINKING-CANARY-777"
    # 1. Unknown extra key & raw arg value never enter diagnostic text
    local_tools = build_tools("local_agent", tags=("host",), handle_catalog=real_handles_available)
    run = LocalAgentRunState.new_run(
        thread_id="leak-1",
        run_id="run-leak",
        parent_call_id="del-leak",
        prompt="Профиль CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    dec1 = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "l1",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                            "step": "hour",
                            secret_key: secret_val,
                        },
                    },
                }
            ],
            thinking=secret_thinking,
        ),
        state=run,
        tools=local_tools,
    )
    assert dec1.diagnostic is not None
    assert "Поле — arguments[extra:1]" in dec1.diagnostic
    assert secret_key not in dec1.diagnostic
    assert secret_val not in dec1.diagnostic
    assert secret_thinking not in dec1.diagnostic

    # 2. Arbitrary map key whose value fails schema uses [key:N] without leaking the key name!
    add_state = AddGraphState.from_admitted_form(
        thread_id="leak-2",
        form=make_onboarding_form(),
        checklist="Чек-лист",
    )
    add_state.handoff_to_curator(
        InspectorArtifact(
            full_desc="Сервер",
            tags=("host",),
            tags_full_desc={"host": "Ubuntu"},
        )
    )
    cur_tools = build_tools("curator")
    dec2 = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "l2",
                    "function": {
                        "name": "confirmation",
                        "arguments": {
                            "short-desc": "Сервер",
                            "server-name": "web-01",
                            "tags-short-desc": {
                                "AAA_UNVERIFIED_CANARY_KEY": 12345,
                                "host": "Ubuntu",
                            },
                        },
                    },
                }
            ],
            thinking=secret_thinking,
        ),
        state=add_state,
        tools=cur_tools,
    )
    assert dec2.diagnostic is not None
    assert "Поле — tags-short-desc[key:1]" in dec2.diagnostic
    assert "AAA_UNVERIFIED_CANARY_KEY" not in dec2.diagnostic
    assert "12345" not in dec2.diagnostic
    assert secret_thinking not in dec2.diagnostic

    # 3. Single-pass substitution: literal {name}/{path} inside pattern schema is NOT re-interpolated
    brace_schema = {
        "type": "object",
        "properties": {"code": {"type": "string", "pattern": "^[a-z]{2,4}$"}},
        "required": ["code"],
        "additionalProperties": False,
    }
    text = format_known_invalid_diagnostic(
        name="custom",
        path="code",
        cause='нарушено ограничение поля — {"pattern":"^[a-z]{2,4}$"}.',
        hint="приведи значение к указанному ограничению.",
        parameters_schema=brace_schema,
        available=["custom"],
    )
    assert '{"pattern":"^[a-z]{2,4}$"}' in text

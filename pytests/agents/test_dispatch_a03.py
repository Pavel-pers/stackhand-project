"""A03 tests: Reply.message parsing, position reconciliation, strict JSON types, and Priorities 1–6.

Covers A-02 check table rows 1, 2, 3, 4, 8, plus deep edge cases for $ref, anyOf/oneOf,
special datetime messages, path escaping, and submit/confirmation graph-state validation.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import BaseModel, ConfigDict, field_validator

from stackhand.agents import (
    ActionExecutionRequest,
    AddGraphState,
    ArbitraryKeySegment,
    ExtraKeySegment,
    InMemoryDispatchEventSink,
    InspectorArtifact,
    LocalAgentRunState,
    NonReplyInspection,
    PropertySegment,
    ReplyInspection,
    TurnMetadata,
    WorkGraphState,
    build_tools,
    dispatch_turn,
    format_field_path,
    inspect_turn_outcome,
    json_type_of,
    parse_reply_message,
)
from stackhand.handles import available
from stackhand.inference import (
    RAW_TOOL_CALLS_KEY,
    Failure,
    NotSent,
    Reply,
    decode_ollama_reply,
)

from .fixtures_h01 import make_exchange_record, make_onboarding_form, make_site_record


def _ollama_reply(
    *,
    content: str = "",
    tool_calls: list[Any] | None = None,
    thinking: str | None = None,
    elapsed_ns: int = 10_000,
) -> Reply:
    msg_body: dict[str, Any] = {"role": "assistant", "content": content}
    if thinking is not None:
        msg_body["thinking"] = thinking
    if tool_calls is not None:
        msg_body["tool_calls"] = tool_calls
    body = {
        "model": "stackhand-qwen38-27b:q8",
        "done": True,
        "done_reason": "stop",
        "message": msg_body,
    }
    return Reply(message=decode_ollama_reply(body), elapsed_ns=elapsed_ns)


# ---------------------------------------------------------------------------
# Check Row 1: 0 calls (0/0), 2 duplicate-ID calls (0/0), unknown (1/0), disallowed tag (1/0)
# ---------------------------------------------------------------------------


def test_row1_zero_duplicate_unknown_and_disallowed_tag_zero_deductions() -> None:
    """Row 1: 0/0 for no-call & 2 duplicate-ID calls; 1/0 for unknown & web.errors without web tag."""
    orch_tools = build_tools("orchestrator")
    host_only_tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    executed_calls: list[ActionExecutionRequest] = []

    def spy_exec(req: ActionExecutionRequest) -> Any:
        executed_calls.append(req)
        return "unexpected"

    # 1a. Plain text (even containing JSON snippet) -> 0/0, 0 executions, 0 deductions
    w1 = WorkGraphState.start(
        thread_id="r1-a",
        prompt="Проверь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    sink1 = InMemoryDispatchEventSink()
    reply_text = _ollama_reply(
        content='{"name":"delegate","arguments":{"server-name":"NAME-SITE-A","prompt":"CPU"}}',
        thinking="T-text",
    )
    dec1 = dispatch_turn(
        reply_text,
        state=w1,
        tools=orch_tools,
        executor=spy_exec,
        event_sink=sink1,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-1a"),
    )
    assert dec1.kind == "retry"
    assert (dec1.fmt_json, dec1.fmt_schema, dec1.format_valid, dec1.executed) == (
        False,
        False,
        False,
        False,
    )
    assert dec1.quota_deducted is False
    assert w1.quotas.to_prompt_limits() == {"delegate": 15, "ask-user": 7, "answer-user+reject": 3}
    assert dec1.problem is not None and dec1.problem.cause == "нативный вызов отсутствует."
    assert len(sink1.by_kind("tool.rejected")) == 1
    assert sink1.validation_for("mc-1a") is not None
    assert sink1.validation_for("mc-1a").format_valid is False  # type: ignore[union-attr]

    # 1b. Two positions with the SAME ID -> 0/0, count=2, 0 deductions, 0 executions
    w2 = WorkGraphState.start(
        thread_id="r1-b",
        prompt="Проверь два сервера",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record(), make_exchange_record()],
    )
    reply_dup = _ollama_reply(
        tool_calls=[
            {
                "id": "same-id-1",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                },
            },
            {
                "id": "same-id-1",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "NAME-EXCHANGE-B", "prompt": "CPU"},
                },
            },
        ]
    )
    dec2 = dispatch_turn(reply_dup, state=w2, tools=orch_tools, executor=spy_exec)
    assert dec2.kind == "retry"
    assert (dec2.fmt_json, dec2.fmt_schema, dec2.format_valid, dec2.executed) == (
        False,
        False,
        False,
        False,
    )
    assert dec2.quota_deducted is False
    assert w2.quotas.delegate_remaining == 15
    assert dec2.problem is not None and dec2.problem.cause == "получено вызовов — 2."
    assert isinstance(dec2.inspection, ReplyInspection) and dec2.inspection.count == 2

    # Even if an SDK deduplicated message.tool_calls down to 1 item, ollama_tool_calls keeps count=2!
    sdk_collapsed = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "same-id-1",
                "name": "delegate",
                "args": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                "type": "tool_call",
            }
        ],
        additional_kwargs={RAW_TOOL_CALLS_KEY: reply_dup.message.additional_kwargs[RAW_TOOL_CALLS_KEY]},
    )
    insp_collapsed = parse_reply_message(sdk_collapsed, orch_tools, role="orchestrator")
    assert insp_collapsed.count == 2
    assert (insp_collapsed.fmt_json, insp_collapsed.fmt_schema) == (False, False)

    # 1c. Unknown action name -> 1/0, 0 deductions, 0 executions
    w3 = WorkGraphState.start(
        thread_id="r1-c",
        prompt="Перезагрузи сервер",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    reply_unknown = _ollama_reply(
        tool_calls=[
            {"id": "u1", "function": {"name": "reboot-server", "arguments": {"force": True}}}
        ]
    )
    dec3 = dispatch_turn(reply_unknown, state=w3, tools=orch_tools, executor=spy_exec)
    assert (dec3.fmt_json, dec3.fmt_schema, dec3.format_valid, dec3.executed) == (
        True,
        False,
        False,
        False,
    )
    assert dec3.quota_deducted is False
    assert w3.quotas.to_prompt_limits() == {"delegate": 15, "ask-user": 7, "answer-user+reject": 3}
    assert dec3.problem is not None and dec3.problem.cause == "действие отсутствует среди разрешённых."

    # Literal comparison without .strip(): " delegate " is disallowed -> 1/0
    reply_padded = _ollama_reply(
        tool_calls=[
            {
                "id": "u2",
                "function": {
                    "name": " delegate",
                    "arguments": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                },
            }
        ]
    )
    insp_padded = parse_reply_message(reply_padded.message, orch_tools, role="orchestrator")
    assert (insp_padded.fmt_json, insp_padded.fmt_schema, insp_padded.recognized_name) == (
        True,
        False,
        None,
    )

    # 1d. web.errors on a host-only server (no 'web' tag) -> 1/0, 0 deductions, 0 executions
    run = LocalAgentRunState.new_run(
        thread_id="r1-d",
        run_id="run-host-only",
        parent_call_id="del-1",
        prompt="Проверь ошибки web",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    reply_web = _ollama_reply(
        tool_calls=[
            {
                "id": "w1",
                "function": {
                    "name": "web.errors",
                    "arguments": {
                        "window": {
                            "start": "2026-10-27T00:00:00Z",
                            "end": "2026-10-28T00:00:00Z",
                        }
                    },
                },
            }
        ]
    )
    dec4 = dispatch_turn(reply_web, state=run, tools=host_only_tools, executor=spy_exec)
    assert (dec4.fmt_json, dec4.fmt_schema, dec4.format_valid, dec4.executed) == (
        True,
        False,
        False,
        False,
    )
    assert dec4.quota_deducted is False
    assert run.quotas.read_remaining == 20
    assert executed_calls == []


# ---------------------------------------------------------------------------
# Check Row 2 & Row 3: delegate unique name vs colliding names + IP disambiguation
# ---------------------------------------------------------------------------


def _colliding_servers() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rec1 = {
        "server_id": "srv-web-1",
        "server-name": "web-prod",
        "short-desc": "Фронтенд основной площадки",
        "tags": ["host", "web"],
        "tags-short-desc": {"host": "Ubuntu 24.04", "web": "Nginx"},
        "conn-info": {"ip": "192.0.2.10", "user": "ops", "ssh_key": "SECRET-1"},
    }
    rec2 = {
        "server_id": "srv-web-2",
        "server-name": "web-prod",
        "short-desc": "Фронтенд резервной площадки",
        "tags": ["host", "web", "docker"],
        "tags-short-desc": {"host": "Ubuntu 24.04", "web": "Nginx", "docker": "Docker"},
        "conn-info": {"ip": "192.0.2.20", "user": "ops", "ssh_key": "SECRET-2"},
    }
    rec3 = {
        "server_id": "srv-db-1",
        "server-name": "db-main",
        "short-desc": "База данных",
        "tags": ["host"],
        "tags-short-desc": {"host": "Debian 12"},
        "conn-info": {"ip": "192.0.2.30", "user": "ops", "ssh_key": "SECRET-3"},
    }
    records: list[dict[str, Any]] = [rec1, rec2, rec3]
    return records, [
        {
            "server_id": r["server_id"],
            "server_name": r["server-name"],
            "ip": r["conn-info"]["ip"],
            "tags": r["tags"],
        }
        for r in records
    ]


def test_row2_delegate_resolution_unique_and_same_name_with_ip() -> None:
    """Row 2: unique name works without IP; same-name selects exact 2nd record via `IP <ip>` line 1."""
    servers, refs = _colliding_servers()
    tools = build_tools("orchestrator")
    captured: list[ActionExecutionRequest] = []

    def handler(req: ActionExecutionRequest) -> str:
        captured.append(req)
        assert req.delegate_target is not None
        return f"OK from {req.delegate_target.server_id}"

    w = WorkGraphState.start(
        thread_id="r2",
        prompt="Проверь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=servers,
    )

    # 2a. Unique name without IP
    reply_unique = _ollama_reply(
        tool_calls=[
            {
                "id": "d-uniq",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "db-main", "prompt": "Проверь загрузку CPU сейчас."},
                },
            }
        ]
    )
    dec_u = dispatch_turn(
        reply_unique, state=w, tools=tools, executor=handler, server_resolver=refs
    )
    assert dec_u.kind == "continue"
    assert (dec_u.fmt_json, dec_u.fmt_schema, dec_u.format_valid, dec_u.executed) == (
        True,
        True,
        True,
        True,
    )
    assert dec_u.delegate_target is not None
    assert dec_u.delegate_target.server_id == "srv-db-1"
    assert dec_u.delegate_target.ip == "192.0.2.30"
    assert dec_u.delegate_target.disambiguated_by_ip is False
    assert dec_u.delegate_target.delegation_prompt == "Проверь загрузку CPU сейчас."
    assert captured[-1].delegate_target == dec_u.delegate_target

    # 2b. Colliding name with second server's canonical IP in line 1
    reply_ip = _ollama_reply(
        tool_calls=[
            {
                "id": "d-ip2",
                "function": {
                    "name": "delegate",
                    "arguments": {
                        "server-name": "web-prod",
                        "prompt": "IP 192.0.2.20\nСобери почасовой профиль CPU за 27 октября.",
                    },
                },
            }
        ]
    )
    dec_ip = dispatch_turn(
        reply_ip, state=w, tools=tools, executor=handler, server_resolver=refs
    )
    assert dec_ip.kind == "continue"
    assert dec_ip.executed is True
    assert dec_ip.delegate_target is not None
    assert dec_ip.delegate_target.server_id == "srv-web-2"
    assert dec_ip.delegate_target.ip == "192.0.2.20"
    assert dec_ip.delegate_target.disambiguated_by_ip is True
    assert dec_ip.delegate_target.delegation_prompt == "Собери почасовой профиль CPU за 27 октября."
    assert dec_ip.delegate_target.raw_prompt == "IP 192.0.2.20\nСобери почасовой профиль CPU за 27 октября."
    assert len(captured) == 2
    assert captured[1].delegate_target is not None
    assert captured[1].delegate_target.server_id == "srv-web-2"


@pytest.mark.parametrize(
    ("server_name", "prompt", "expected_path", "expected_cause"),
    [
        ("missing-srv", "Замерь CPU", "server-name", "сервер с таким именем не найден."),
        ("web-prod", "Замерь CPU без IP", "prompt", "поручение не определяет один сервер."),
        ("web-prod", "IP 192.0.2.99\nЗамерь CPU", "prompt", "поручение не определяет один сервер."),
        ("web-prod", "IP 192.0.2.30\nЗамерь CPU", "prompt", "поручение не определяет один сервер."),
        ("web-prod", "IP 192.0.2.20", "prompt", "поручение не определяет один сервер."),
        ("web-prod", "IP 192.0.2.20\n   \n", "prompt", "поручение не определяет один сервер."),
        ("web-prod", "ip 192.0.2.20\nЗамерь CPU", "prompt", "поручение не определяет один сервер."),
        ("web-prod", "IP 192.0.2.20 лишнее\nЗамерь CPU", "prompt", "поручение не определяет один сервер."),
    ],
)
def test_row3_delegate_state_errors_after_schema_zero_ssh_zero_exec(
    server_name: str,
    prompt: str,
    expected_path: str,
    expected_cause: str,
) -> None:
    """Row 3: unknown name (`server-name`) or bad/missing IP (`prompt`) -> 1/1, 1 deduction, 0 SSH/exec."""
    servers, refs = _colliding_servers()
    tools = build_tools("orchestrator")
    ssh_or_handler_calls = 0

    def forbidden_handler(_req: ActionExecutionRequest) -> str:
        nonlocal ssh_or_handler_calls
        ssh_or_handler_calls += 1
        raise AssertionError("SSH preflight / handler must NEVER be called on rejected delegate")

    w = WorkGraphState.start(
        thread_id="r3",
        prompt="Замерь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=servers,
    )
    sink = InMemoryDispatchEventSink()
    reply = _ollama_reply(
        tool_calls=[
            {
                "id": "d-bad",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": server_name, "prompt": prompt},
                },
            }
        ]
    )
    dec = dispatch_turn(
        reply,
        state=w,
        tools=tools,
        executor=forbidden_handler,
        server_resolver=refs,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-r3"),
    )
    assert dec.kind == "retry"
    assert (dec.fmt_json, dec.fmt_schema, dec.format_valid, dec.executed) == (
        True,
        True,
        True,
        False,
    )
    assert dec.quota_deducted is True
    assert w.quotas.delegate_remaining == 14
    assert w.consecutive_failures.as_tuple() == (1, 0)
    assert dec.problem is not None
    assert dec.problem.path == expected_path
    assert dec.problem.cause == expected_cause
    assert dec.diagnostic is not None
    assert f"Поле — {expected_path}" in dec.diagnostic
    assert f"Причина — {expected_cause}" in dec.diagnostic
    assert ssh_or_handler_calls == 0
    assert len(sink.by_kind("tool.started")) == 0
    assert len(sink.by_kind("tool.finished")) == 0
    assert len(sink.by_kind("tool.rejected")) == 1
    rej = sink.by_kind("tool.rejected")[0]
    assert rej.payload["format_valid"] is True
    assert rej.payload["fmt_json"] is True
    assert rej.payload["fmt_schema"] is True
    assert rej.payload["executed"] is False


# ---------------------------------------------------------------------------
# Check Row 4: Single position in two fields + text or broken args; Failure(protocol)
# ---------------------------------------------------------------------------


def test_row4_dual_field_single_deduction_content_and_arguments_and_failure_protocol() -> None:
    """Row 4: 1 call visible in tool_calls + ollama_tool_calls -> 1 deduction; Failure -> no format check."""
    tools = build_tools("orchestrator")
    sink = InMemoryDispatchEventSink()

    # 4a. Same single call in BOTH tool_calls AND ollama_tool_calls + visible text -> path="content", 1 deduction
    w1 = WorkGraphState.start(
        thread_id="r4-a",
        prompt="Замерь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    reply_with_text = _ollama_reply(
        content="Сейчас делегирую проверку на сервер.",
        thinking="Отдельный thinking разрешён",
        tool_calls=[
            {
                "id": "c-text",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "NAME-SITE-A", "prompt": "Замерь CPU"},
                },
            }
        ],
    )
    assert len(reply_with_text.message.tool_calls) == 1
    assert len(reply_with_text.message.additional_kwargs[RAW_TOOL_CALLS_KEY]) == 1

    dec1 = dispatch_turn(
        reply_with_text,
        state=w1,
        tools=tools,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-4a"),
    )
    assert dec1.kind == "retry"
    assert (dec1.fmt_json, dec1.fmt_schema, dec1.format_valid, dec1.executed) == (
        False,
        False,
        False,
        False,
    )
    assert dec1.quota_deducted is True
    assert w1.quotas.delegate_remaining == 14  # deducted ONCE, not twice!
    assert dec1.problem is not None
    assert dec1.problem.path == "content"
    assert dec1.problem.cause == "обнаружен текст вне вызова."
    assert dec1.diagnostic is not None and "Схема аргументов — " in dec1.diagnostic

    # Whitespace-only content + thinking is ALLOWED (NOT Priority 2)
    reply_ws = _ollama_reply(
        content="   \n\t ",
        thinking="Размышление внутри thinking допустимо",
        tool_calls=[
            {
                "id": "c-ws",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "NAME-SITE-A", "prompt": "Замерь CPU"},
                },
            }
        ],
    )
    insp_ws = inspect_turn_outcome(reply_ws, tools, role="orchestrator", state=w1)
    assert isinstance(insp_ws, ReplyInspection)
    assert insp_ws.passed_format_and_state is True

    # Extraneous content block in list content is rejected at Priority 2
    list_block_msg = AIMessage(
        content=[
            {"type": "thinking", "thinking": "ok"},
            {"type": "text", "text": "Пояснение рядом с вызовом"},
        ],
        tool_calls=[
            {
                "id": "c-blk",
                "name": "delegate",
                "args": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                "type": "tool_call",
            }
        ],
        additional_kwargs={
            RAW_TOOL_CALLS_KEY: [
                {
                    "id": "c-blk",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                    },
                }
            ]
        },
    )
    insp_blk = parse_reply_message(list_block_msg, tools, role="orchestrator")
    assert insp_blk.problem is not None and insp_blk.problem.path == "content"

    # 4b. Single call visible in invalid_tool_calls + ollama_tool_calls with corrupted args -> path="arguments", 1 deduction
    w2 = WorkGraphState.start(
        thread_id="r4-b",
        prompt="Замерь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    reply_broken_args = _ollama_reply(
        tool_calls=[
            {
                "id": "c-bad-args",
                "function": {"name": "delegate", "arguments": '{"server-name": "broken'},
            }
        ]
    )
    assert len(reply_broken_args.message.invalid_tool_calls) == 1
    assert len(reply_broken_args.message.additional_kwargs[RAW_TOOL_CALLS_KEY]) == 1

    dec2 = dispatch_turn(
        reply_broken_args,
        state=w2,
        tools=tools,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t2", model_call_id="mc-4b"),
    )
    assert dec2.kind == "retry"
    assert (dec2.fmt_json, dec2.fmt_schema, dec2.format_valid, dec2.executed) == (
        False,
        False,
        False,
        False,
    )
    assert dec2.quota_deducted is True
    assert w2.quotas.delegate_remaining == 14
    assert dec2.problem is not None
    assert dec2.problem.path == "arguments"
    assert dec2.problem.cause == "ожидается один объект аргументов JSON."
    # RejectedAttemptEvent stores arguments=None for unparsed args
    assert len(w2.history) == 1
    assert w2.history[0].to_record_dict() == {"arguments": None, "count": 1, "name": "delegate"}  # type: ignore[union-attr]

    # 4c. Failure(protocol) and NotSent -> NO format check, NO tool.rejected, NO history record
    w3 = WorkGraphState.start(
        thread_id="r4-c",
        prompt="Замерь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    sink_fail = InMemoryDispatchEventSink()
    failure_proto = Failure(kind="protocol", detail="malformed JSON envelope", elapsed_ns=5000)
    insp_fail = inspect_turn_outcome(failure_proto, tools, role="orchestrator", state=w3)
    assert isinstance(insp_fail, NonReplyInspection)
    assert insp_fail.format_valid is None

    dec_fail = dispatch_turn(
        failure_proto,
        state=w3,
        tools=tools,
        event_sink=sink_fail,
        meta=TurnMetadata(turn_id="t3", model_call_id="mc-4c"),
    )
    assert dec_fail.kind == "close"
    assert dec_fail.close_reason == "internal_error"
    assert dec_fail.format_valid is None
    assert dec_fail.fmt_json is None
    assert dec_fail.fmt_schema is None
    assert dec_fail.executed is False
    assert sink_fail.events == []
    assert sink_fail.validations == {}
    assert w3.history == []
    assert w3.quotas.delegate_remaining == 15

    # NotSent(context_overflow) and NotSent(model_call_limit) also bypass format check
    w4 = WorkGraphState.start(
        thread_id="r4-d",
        prompt="Замерь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    dec_ovf = dispatch_turn(
        NotSent(reason="context_overflow", input_tokens=57345, attempts_sent=0),
        state=w4,
        tools=tools,
        event_sink=sink_fail,
    )
    assert dec_ovf.close_reason == "internal_error"
    assert dec_ovf.format_valid is None
    assert sink_fail.events == []

    w5 = WorkGraphState.start(
        thread_id="r4-e",
        prompt="Замерь CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    dec_lim = dispatch_turn(
        NotSent(reason="model_call_limit", input_tokens=1000, attempts_sent=1),
        state=w5,
        tools=tools,
        event_sink=sink_fail,
    )
    assert dec_lim.close_reason == "model_limit"
    assert dec_lim.format_valid is None
    assert sink_fail.events == []


# ---------------------------------------------------------------------------
# Check Row 8: web.errors.status on REAL stackhand.handles schema + strict JSON types
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_json_status", "expected_valid", "expected_cause"),
    [
        ('"502"', False, "ожидается integer или null, получено string."),
        ("true", False, "ожидается integer или null, получено boolean."),
        ("502.0", False, "ожидается integer или null, получено number."),
        ("1e2", False, "ожидается integer или null, получено number."),
        ("5e2", False, "ожидается integer или null, получено number."),
        ("200", False, 'нарушено ограничение поля — {"minimum":400}.'),
        ("600", False, 'нарушено ограничение поля — {"maximum":599}.'),
        ("502", True, None),
        ("null", True, None),
    ],
)
def test_row8_real_web_errors_status_strict_json_types_and_bounds(
    raw_json_status: str,
    expected_valid: bool,
    expected_cause: str | None,
) -> None:
    """Row 8: real stackhand.handles `web.errors` schema rejects string/bool/float/1e2/out-of-range."""
    tools = build_tools("local_agent", tags=("host", "web"), handle_catalog=available)
    # Parse via json.loads exactly as HTTP JSON arrives from Ollama!
    raw_args = json.loads(
        f'{{"window":{{"start":"2026-10-27T00:00:00Z","end":"2026-10-28T00:00:00Z"}},"status":{raw_json_status}}}'
    )
    reply = _ollama_reply(
        tool_calls=[{"id": "we-1", "function": {"name": "web.errors", "arguments": raw_args}}]
    )
    insp = parse_reply_message(reply.message, tools, role="local_agent")
    assert insp.fmt_json is True
    assert insp.fmt_schema is expected_valid
    assert insp.format_valid is expected_valid
    if expected_valid:
        assert insp.problem is None
        assert insp.parsed_model is not None
    else:
        assert insp.problem is not None
        assert insp.problem.path == "status"
        assert insp.problem.cause == expected_cause


def test_raw_json_types_preserved_even_if_sdk_coerced_tool_calls() -> None:
    """If LangChain tool_calls normalized `'502'` -> `502`, raw ollama_tool_calls still rejects string."""
    tools = build_tools("local_agent", tags=("host", "web"), handle_catalog=available)
    msg = AIMessage(
        content="",
        tool_calls=[
            {
                "id": "coerced-1",
                "name": "web.errors",
                "args": {
                    "window": {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"},
                    "status": 502,  # coerced by hypothetical SDK!
                },
                "type": "tool_call",
            }
        ],
        additional_kwargs={
            RAW_TOOL_CALLS_KEY: [
                {
                    "id": "coerced-1",
                    "function": {
                        "name": "web.errors",
                        "arguments": {
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                            "status": "502",  # original raw JSON string!
                        },
                    },
                }
            ]
        },
    )
    insp = parse_reply_message(msg, tools, role="local_agent")
    assert (insp.fmt_json, insp.fmt_schema, insp.format_valid) == (True, False, False)
    assert insp.problem is not None
    assert insp.problem.path == "status"
    assert insp.problem.cause == "ожидается integer или null, получено string."


def test_datetime_special_messages_window_and_as_of() -> None:
    """Special ISO 8601 datetime error messages for window.start/end and web.cert_expiry.as_of."""
    tools = build_tools("local_agent", tags=("host", "web"), handle_catalog=available)

    # window.start without timezone -> special window datetime message
    r1 = _ollama_reply(
        tool_calls=[
            {
                "id": "dt-1",
                "function": {
                    "name": "host.load_profile",
                    "arguments": {
                        "resource": "cpu",
                        "window": {"start": "2026-10-27T00:00:00", "end": "2026-10-28T00:00:00Z"},
                        "step": "hour",
                    },
                },
            }
        ]
    )
    i1 = parse_reply_message(r1.message, tools, role="local_agent")
    assert i1.problem is not None
    assert i1.problem.path == "window.start"
    assert i1.problem.cause == "ожидается дата и время ISO 8601 с часовым поясом."
    assert i1.problem.hint == "передай календарную границу со смещением или Z, сохрани запрошенный период."

    # window.end impossible calendar date -> special window datetime message
    r2 = _ollama_reply(
        tool_calls=[
            {
                "id": "dt-2",
                "function": {
                    "name": "host.load_profile",
                    "arguments": {
                        "resource": "cpu",
                        "window": {"start": "2026-02-27T00:00:00Z", "end": "2026-02-30T00:00:00Z"},
                        "step": "hour",
                    },
                },
            }
        ]
    )
    i2 = parse_reply_message(r2.message, tools, role="local_agent")
    assert i2.problem is not None
    assert i2.problem.path == "window.end"
    assert i2.problem.cause == "ожидается дата и время ISO 8601 с часовым поясом."

    # web.cert_expiry.as_of bad string -> special as_of datetime message
    r3 = _ollama_reply(
        tool_calls=[
            {
                "id": "dt-3",
                "function": {
                    "name": "web.cert_expiry",
                    "arguments": {"site": "portal", "as_of": "2026-12-08"},
                },
            }
        ]
    )
    i3 = parse_reply_message(r3.message, tools, role="local_agent")
    assert i3.problem is not None
    assert i3.problem.path == "as_of"
    assert i3.problem.cause == "ожидается дата и время ISO 8601 с часовым поясом."
    assert (
        i3.problem.hint
        == "передай момент расчёта со смещением или Z. Если нужен момент наблюдения, опусти as_of."
    )

    # web.cert_expiry.as_of wrong type (int) -> type error, NOT datetime format error
    r4 = _ollama_reply(
        tool_calls=[
            {
                "id": "dt-4",
                "function": {
                    "name": "web.cert_expiry",
                    "arguments": {"as_of": 1700000000},
                },
            }
        ]
    )
    i4 = parse_reply_message(r4.message, tools, role="local_agent")
    assert i4.problem is not None
    assert i4.problem.path == "as_of"
    assert i4.problem.cause == "ожидается string или null, получено integer."


# ---------------------------------------------------------------------------
# Priority 3 malformed call structure, $ref/oneOf, path formatting, submit & confirmation state
# ---------------------------------------------------------------------------


def test_priority3_malformed_structure_and_non_string_name() -> None:
    """Priority 3: missing function object, non-str name, invalid envelope type with/without known name."""
    tools = build_tools("orchestrator")

    # Missing function object -> no recognized name, tool_calls[0]
    r_no_fn = _ollama_reply(tool_calls=[{"id": "m1"}])
    i_no_fn = parse_reply_message(r_no_fn.message, tools, role="orchestrator")
    assert (i_no_fn.fmt_json, i_no_fn.fmt_schema, i_no_fn.recognized_name) == (False, False, None)
    assert i_no_fn.problem is not None
    assert i_no_fn.problem.path == "tool_calls[0]"
    assert i_no_fn.problem.cause == "нарушена структура нативного вызова."
    assert i_no_fn.template == "no_single_name"

    # Non-string name (int 42) -> Priority 3 (structure), NOT Priority 4
    r_int_name = _ollama_reply(tool_calls=[{"id": "m2", "function": {"name": 42, "arguments": {}}}])
    i_int = parse_reply_message(r_int_name.message, tools, role="orchestrator")
    assert i_int.problem is not None
    assert i_int.problem.path == "tool_calls[0]"
    assert i_int.problem.cause == "нарушена структура нативного вызова."

    # Empty string name -> Priority 4 (missing/empty name -> action not in allowed)
    r_empty_name = _ollama_reply(tool_calls=[{"id": "m3", "function": {"name": "", "arguments": {}}}])
    i_empty = parse_reply_message(r_empty_name.message, tools, role="orchestrator")
    assert (i_empty.fmt_json, i_empty.fmt_schema) == (False, False)
    assert i_empty.problem is not None
    assert i_empty.problem.cause == "действие отсутствует среди разрешённых."

    # Malformed type field with unambiguously extracted allowed name -> known_invalid + schema
    r_bad_type = _ollama_reply(
        tool_calls=[
            {
                "id": "m4",
                "type": "invalid_kind",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "web", "prompt": "CPU"},
                },
            }
        ]
    )
    i_bad_type = parse_reply_message(r_bad_type.message, tools, role="orchestrator")
    assert i_bad_type.recognized_name == "delegate"
    assert i_bad_type.template == "known_invalid"
    assert i_bad_type.problem is not None and i_bad_type.problem.path == "tool_calls[0]"
    assert i_bad_type.parameters_schema is not None


def test_submit_and_confirmation_state_checks_and_word_limits() -> None:
    """Priority 6 state checks for submit (host, missing/extra tags) and confirmation (tags + word counts)."""
    insp_tools = build_tools("inspector", handle_catalog=available)
    cur_tools = build_tools("curator")
    add_state = AddGraphState.from_admitted_form(
        thread_id="state-add",
        form=make_onboarding_form(),
        checklist="Чек-лист",
    )

    # submit without 'host' -> path="tags"
    r_no_host = _ollama_reply(
        tool_calls=[
            {
                "id": "s1",
                "function": {
                    "name": "submit",
                    "arguments": {
                        "full-desc": "Веб-сервер",
                        "tags": ["web"],
                        "tags-full-desc": {"web": "Nginx"},
                    },
                },
            }
        ]
    )
    i_no_host = inspect_turn_outcome(r_no_host, insp_tools, role="inspector", state=add_state)
    assert isinstance(i_no_host, ReplyInspection)
    assert (i_no_host.fmt_json, i_no_host.fmt_schema, i_no_host.format_valid) == (True, True, True)
    assert i_no_host.problem is not None
    assert i_no_host.problem.path == "tags"
    assert i_no_host.problem.cause == "в результатах осмотра отсутствует тег host."

    # submit missing 'unsupported:db' in tags-full-desc -> bracket JSON key path!
    r_miss_unsup = _ollama_reply(
        tool_calls=[
            {
                "id": "s2",
                "function": {
                    "name": "submit",
                    "arguments": {
                        "full-desc": "Сервер с СУБД",
                        "tags": ["host", "unsupported:db", "web"],
                        "tags-full-desc": {"host": "Ubuntu"},
                    },
                },
            }
        ]
    )
    i_miss = inspect_turn_outcome(r_miss_unsup, insp_tools, role="inspector", state=add_state)
    assert isinstance(i_miss, ReplyInspection) and i_miss.problem is not None
    # Unicode order: 'unsupported:db' < 'web'
    assert i_miss.problem.path == 'tags-full-desc["unsupported:db"]'
    assert i_miss.problem.cause == "для тега отсутствует описание."

    # submit with extra tag in tags-full-desc -> tags-full-desc[extra:1]
    r_extra = _ollama_reply(
        tool_calls=[
            {
                "id": "s3",
                "function": {
                    "name": "submit",
                    "arguments": {
                        "full-desc": "Сервер",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Ubuntu", "secret_tag": "extra"},
                    },
                },
            }
        ]
    )
    i_extra = inspect_turn_outcome(r_extra, insp_tools, role="inspector", state=add_state)
    assert isinstance(i_extra, ReplyInspection) and i_extra.problem is not None
    assert i_extra.problem.path == "tags-full-desc[extra:1]"
    assert i_extra.problem.cause == "описание относится к постороннему тегу."

    # Curator confirmation word count checks (exact U+2014 and U+2013 dashes!)
    artifact = InspectorArtifact(
        full_desc="Полное описание сервера",
        tags=("host", "unsupported:db", "web"),
        tags_full_desc={"host": "Ubuntu", "unsupported:db": "PG 16", "web": "Nginx"},
    )
    add_state.handoff_to_curator(artifact)

    # 5 words in server-name (limit 1–4)
    r_5words = _ollama_reply(
        tool_calls=[
            {
                "id": "c1",
                "function": {
                    "name": "confirmation",
                    "arguments": {
                        "short-desc": "Основной сервер",
                        "server-name": "один два три четыре пять",
                        "tags-short-desc": {
                            "host": "Ubuntu",
                            "unsupported:db": "PG",
                            "web": "Nginx",
                        },
                    },
                },
            }
        ]
    )
    i_5w = inspect_turn_outcome(r_5words, cur_tools, role="curator", state=add_state)
    assert isinstance(i_5w, ReplyInspection) and i_5w.problem is not None
    assert i_5w.format_valid is True
    assert i_5w.problem.path == "server-name"
    assert i_5w.problem.cause == "требуется слов — 1–4."
    assert i_5w.problem.hint == "уложись в указанные границы, сохрани смысл поля."

    # 50 words in short-desc (limit 1–49)
    r_50words = _ollama_reply(
        tool_calls=[
            {
                "id": "c2",
                "function": {
                    "name": "confirmation",
                    "arguments": {
                        "short-desc": " ".join(["слово"] * 50),
                        "server-name": "web-01",
                        "tags-short-desc": {
                            "host": "Ubuntu",
                            "unsupported:db": "PG",
                            "web": "Nginx",
                        },
                    },
                },
            }
        ]
    )
    i_50w = inspect_turn_outcome(r_50words, cur_tools, role="curator", state=add_state)
    assert isinstance(i_50w, ReplyInspection) and i_50w.problem is not None
    assert i_50w.problem.path == "short-desc"
    assert i_50w.problem.cause == "требуется слов — 1–49."

    # 31 words in tags-short-desc for 'unsupported:db' and 'web' -> Unicode order picks unsupported:db first!
    r_31words = _ollama_reply(
        tool_calls=[
            {
                "id": "c3",
                "function": {
                    "name": "confirmation",
                    "arguments": {
                        "short-desc": " ".join(["слово"] * 49),
                        "server-name": "один два три четыре",
                        "tags-short-desc": {
                            "host": " ".join(["слово"] * 30),
                            "unsupported:db": " ".join(["слово"] * 31),
                            "web": " ".join(["слово"] * 31),
                        },
                    },
                },
            }
        ]
    )
    i_31w = inspect_turn_outcome(r_31words, cur_tools, role="curator", state=add_state)
    assert isinstance(i_31w, ReplyInspection) and i_31w.problem is not None
    assert i_31w.problem.path == 'tags-short-desc["unsupported:db"]'
    assert i_31w.problem.cause == "требуется слов — 1–30."


def test_path_formatting_escaping_oneof_and_custom_pydantic_validator() -> None:
    """Verify bracket quoting, control/line-separator escaping, oneOf ambiguity, and Pydantic hook."""
    assert format_field_path(()) == "arguments"
    assert format_field_path(("server-name",)) == "server-name"
    assert format_field_path(("window", "start")) == "window.start"
    assert format_field_path(("tags", 0)) == "tags[0]"
    assert format_field_path((ExtraKeySegment(1),)) == "arguments[extra:1]"
    assert format_field_path(("window", ExtraKeySegment(2))) == "window[extra:2]"
    assert format_field_path(("tags-short-desc", ArbitraryKeySegment(1))) == "tags-short-desc[key:1]"
    assert format_field_path((PropertySegment("a.b"),)) == 'arguments["a.b"]'
    assert format_field_path((PropertySegment("line\nsep\u2028\x7f"),)) == (
        'arguments["line\\nsep\\u2028\\u007f"]'
    )
    assert json_type_of(True) == "boolean"
    assert json_type_of(1) == "integer"
    assert json_type_of(1.0) == "number"
    assert json_type_of(None) == "null"

    # oneOf ambiguity -> generic schema error
    oneof_tools = [
        {
            "type": "function",
            "function": {
                "name": "custom_op",
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "x": {
                            "oneOf": [
                                {"type": "integer", "minimum": 0},
                                {"type": "integer", "maximum": 10},
                            ]
                        }
                    },
                    "required": ["x"],
                },
            },
        }
    ]
    r_ambig = _ollama_reply(
        tool_calls=[{"id": "o1", "function": {"name": "custom_op", "arguments": {"x": 5}}}]
    )
    i_ambig = parse_reply_message(r_ambig.message, oneof_tools)
    assert i_ambig.problem is not None
    assert i_ambig.problem.path == "x"
    assert i_ambig.problem.cause == "значение поля не соответствует схеме."

    # Custom Pydantic validator hook after schema passes
    class EvenOnly(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        n: int

        @field_validator("n")
        @classmethod
        def _must_be_even(cls, v: int) -> int:
            if v % 2 != 0:
                raise ValueError("secret-internal-msg")
            return v

    custom_tools = [
        {
            "type": "function",
            "function": {
                "name": "even_op",
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"n": {"type": "integer"}},
                    "required": ["n"],
                },
            },
        }
    ]
    r_odd = _ollama_reply(
        tool_calls=[{"id": "e1", "function": {"name": "even_op", "arguments": {"n": 3}}}]
    )
    i_odd = parse_reply_message(r_odd.message, custom_tools, validators={"even_op": EvenOnly})
    assert i_odd.problem is not None
    assert i_odd.problem.path == "n"
    assert i_odd.problem.cause == "значение поля не соответствует схеме."
    assert "secret-internal-msg" not in i_odd.problem.cause


@pytest.mark.parametrize(
    ("prop_schema", "bad_val", "expected_cause"),
    [
        ({"type": "integer", "minimum": 10}, 5, 'нарушено ограничение поля — {"minimum":10}.'),
        ({"type": "integer", "maximum": 10}, 15, 'нарушено ограничение поля — {"maximum":10}.'),
        ({"type": "integer", "exclusiveMinimum": 10}, 10, 'нарушено ограничение поля — {"exclusiveMinimum":10}.'),
        ({"type": "integer", "exclusiveMaximum": 10}, 10, 'нарушено ограничение поля — {"exclusiveMaximum":10}.'),
        ({"type": "integer", "multipleOf": 5}, 7, 'нарушено ограничение поля — {"multipleOf":5}.'),
        ({"type": "string", "minLength": 3}, "ab", 'нарушено ограничение поля — {"minLength":3}.'),
        ({"type": "string", "maxLength": 3}, "abcd", 'нарушено ограничение поля — {"maxLength":3}.'),
        ({"type": "string", "pattern": "^[a-z]+$"}, "123", 'нарушено ограничение поля — {"pattern":"^[a-z]+$"}.'),
        ({"type": "array", "minItems": 2}, [1], 'нарушено ограничение поля — {"minItems":2}.'),
        ({"type": "array", "maxItems": 1}, [1, 2], 'нарушено ограничение поля — {"maxItems":1}.'),
        ({"type": "object", "minProperties": 2}, {"a": 1}, 'нарушено ограничение поля — {"minProperties":2}.'),
        ({"type": "object", "maxProperties": 1}, {"a": 1, "b": 2}, 'нарушено ограничение поля — {"maxProperties":1}.'),
        ({"type": "string", "format": "uuid"}, "not-a-uuid", 'нарушено ограничение поля — {"format":"uuid"}.'),
        # Schema declaration order of multiple constraints of same kind:
        ({"type": "integer", "multipleOf": 5, "minimum": 10}, 3, 'нарушено ограничение поля — {"multipleOf":5}.'),
        ({"type": "integer", "minimum": 10, "multipleOf": 5}, 3, 'нарушено ограничение поля — {"minimum":10}.'),
        # enum & const without explicit `type` infer type first:
        ({"enum": ["a", "b"]}, 7, "ожидается string, получено integer."),
        ({"enum": ["a", "b"]}, "c", 'допустимые значения — ["a","b"].'),
        ({"enum": [0, 1]}, True, "ожидается integer, получено boolean."),
        ({"const": 42}, "42", "ожидается integer, получено string."),
        ({"const": 42}, 43, "допустимые значения — [42]."),
    ],
)
def test_all_13_constraint_rule_keys_and_enum_const_type_inference(
    prop_schema: dict[str, Any],
    bad_val: Any,
    expected_cause: str,
) -> None:
    """All 13 rule keys, schema constraint ordering, and enum/const type inference match canon."""
    tools = [
        {
            "type": "function",
            "function": {
                "name": "rule_op",
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"v": prop_schema},
                    "required": ["v"],
                },
            },
        }
    ]
    r = _ollama_reply(
        tool_calls=[{"id": "rk-1", "function": {"name": "rule_op", "arguments": {"v": bad_val}}}]
    )
    insp = parse_reply_message(r.message, tools)
    assert (insp.fmt_json, insp.fmt_schema, insp.format_valid) == (True, False, False)
    assert insp.problem is not None
    assert insp.problem.path == "v"
    assert insp.problem.cause == expected_cause


def test_real_load_peaks_number_and_log_errors_nullable_ref_window() -> None:
    """Real host.load_peaks (number accepts int, rejects bool/str) & host.log_errors (anyOf $ref|null)."""
    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    w = {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"}

    # host.load_peaks threshold_pct: int 80 & float 80.5 valid; True & "80" rejected; 101 -> maximum
    for good_pct in (80, 80.5):
        r = _ollama_reply(
            tool_calls=[
                {
                    "id": "lp-ok",
                    "function": {
                        "name": "host.load_peaks",
                        "arguments": {"resource": "cpu", "threshold_pct": good_pct, "window": w},
                    },
                }
            ]
        )
        assert parse_reply_message(r.message, tools, role="local_agent").passed_schema is True

    r_bool = _ollama_reply(
        tool_calls=[
            {
                "id": "lp-b",
                "function": {
                    "name": "host.load_peaks",
                    "arguments": {"resource": "cpu", "threshold_pct": True, "window": w},
                },
            }
        ]
    )
    i_bool = parse_reply_message(r_bool.message, tools, role="local_agent")
    assert i_bool.problem is not None and i_bool.problem.cause == "ожидается number, получено boolean."

    r_max = _ollama_reply(
        tool_calls=[
            {
                "id": "lp-m",
                "function": {
                    "name": "host.load_peaks",
                    "arguments": {"resource": "cpu", "threshold_pct": 101, "window": w},
                },
            }
        ]
    )
    i_max = parse_reply_message(r_max.message, tools, role="local_agent")
    assert i_max.problem is not None and i_max.problem.cause == 'нарушено ограничение поля — {"maximum":100}.'

    # host.log_errors window: anyOf[$ref Window, null]
    r_null = _ollama_reply(
        tool_calls=[{"id": "le-1", "function": {"name": "host.log_errors", "arguments": {"window": None}}}]
    )
    assert parse_reply_message(r_null.message, tools, role="local_agent").passed_schema is True

    r_int = _ollama_reply(
        tool_calls=[{"id": "le-2", "function": {"name": "host.log_errors", "arguments": {"window": 42}}}]
    )
    i_int = parse_reply_message(r_int.message, tools, role="local_agent")
    assert i_int.problem is not None and i_int.problem.cause == "ожидается object или null, получено integer."

    r_extra = _ollama_reply(
        tool_calls=[
            {
                "id": "le-3",
                "function": {
                    "name": "host.log_errors",
                    "arguments": {"window": {**w, "bogus": 1}},
                },
            }
        ]
    )
    i_extra = parse_reply_message(r_extra.message, tools, role="local_agent")
    assert i_extra.problem is not None and i_extra.problem.path == "window[extra:1]"


def test_delegate_canonical_ipv6_strict_match() -> None:
    """Colliding IPv6 servers require exact canonical IPv6 form in line 1 (`IP 2001:db8::2`)."""
    servers = [
        {
            "server-name": "edge",
            "short-desc": "Edge 1",
            "tags": ["host"],
            "tags-short-desc": {"host": "Linux"},
            "conn-info": {"ip": "2001:db8::1", "user": "ops", "ssh_key": "K1"},
        },
        {
            "server-name": "edge",
            "short-desc": "Edge 2",
            "tags": ["host"],
            "tags-short-desc": {"host": "Linux"},
            "conn-info": {"ip": "2001:db8::2", "user": "ops", "ssh_key": "K2"},
        },
    ]
    w = WorkGraphState.start(
        thread_id="ipv6",
        prompt="Проверь edge",
        received_at="2026-10-27T07:00:00Z",
        servers=servers,
    )
    tools = build_tools("orchestrator")

    # Non-canonical expanded IPv6 rejected with path="prompt"
    r_noncanon = _ollama_reply(
        tool_calls=[
            {
                "id": "v6-bad",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "edge", "prompt": "IP 2001:0db8::2\nЗамерь CPU"},
                },
            }
        ]
    )
    i_bad = inspect_turn_outcome(r_noncanon, tools, role="orchestrator", state=w)
    assert isinstance(i_bad, ReplyInspection) and i_bad.problem is not None
    assert i_bad.problem.path == "prompt"

    # Exact canonical IPv6 selects 2nd record
    r_canon = _ollama_reply(
        tool_calls=[
            {
                "id": "v6-ok",
                "function": {
                    "name": "delegate",
                    "arguments": {"server-name": "edge", "prompt": "IP 2001:db8::2\nЗамерь CPU"},
                },
            }
        ]
    )
    i_ok = inspect_turn_outcome(r_canon, tools, role="orchestrator", state=w)
    assert isinstance(i_ok, ReplyInspection) and i_ok.passed_format_and_state
    assert i_ok.delegate_target is not None and i_ok.delegate_target.ip == "2001:db8::2"


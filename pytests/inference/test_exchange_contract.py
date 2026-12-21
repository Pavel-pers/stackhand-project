"""Contract tests for Phase I-1 exchange behavior (Acceptance Rows 2–9 & Invariants 1–7)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from pytests.inference.fixtures import (
    DIAGNOSTIC_D1,
    DIAGNOSTIC_D2,
    GRAPH_REJECTION_MARKER,
    H02_ERR_INFRA,
    H02_ERR_INVALID_PARAM,
    H02_ERR_NO_DATA,
    H02_LOAD_PROFILE_TRUNCATED,
    H02_LOG_EXCERPT_OBSERVED,
    H02_NOW_RESOURCES_1,
    H02_NOW_RESOURCES_2,
    LOCAL_AGENT_TOOLS,
    TOOL_HOST_LOAD_PROFILE,
    TOOL_HOST_NOW_RESOURCES,
    A03ReceiverDouble,
    WireRecorder,
    clarification_after_answer_user_input,
    local_agent_input,
    ollama_envelope,
    orchestrator_input,
    two_rejected_delegates_input,
)
from stackhand.inference import (
    LOCAL_TOOL_CALL_IDS_KEY,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    EngineMetrics,
    Failure,
    ModelConfig,
    ModelInput,
    OllamaAttempt,
    Reply,
    RequestPreparationError,
    extract_engine_metrics,
    local_tool_call_ids,
)
from stackhand.inference.types import (
    ENGINE_DURATION_KEYS,
    USAGE_COUNT_KEYS,
    is_local_tool_call_id,
)


async def test_parse_all_reply_shapes_and_zero_executions() -> None:
    """Acceptance Row 2 (Разбор): every parseable Ollama envelope yields one Reply, 0 executions."""
    raw_text_with_call = [
        {"id": "call-tc-1", "function": {"name": "host.now_resources", "arguments": {}}}
    ]
    raw_unknown = [
        {
            "id": "call-unk-2",
            "function": {"name": "host.reboot_now", "arguments": {"force": True, "delay": 1}},
        }
    ]
    raw_malformed = [
        {"id": "call-bad-json", "function": {"name": "host.load_profile", "arguments": "{broken"}},
        {"id": "call-bad-list", "function": {"name": "host.load_profile", "arguments": ["cpu"]}},
        {"id": "call-missing-fn"},
    ]
    raw_string_list_arg = [
        {
            "id": "call-str-4",
            "function": {
                "name": "host.load_profile",
                "arguments": {
                    "resource": '["cpu"]',
                    "step": "hour",
                    "flag_bool": True,
                    "count_int": 1,
                    "functionName": "host.load_profile",
                },
            },
        }
    ]
    raw_duplicate_ids = [
        {"id": "dup-id-99", "function": {"name": "host.now_resources", "arguments": {}}},
        {
            "id": "dup-id-99",
            "function": {"name": "host.load_profile", "arguments": {"resource": "cpu"}},
        },
    ]

    wire = WireRecorder(
        ollama_envelope(content="Загрузка сервера сейчас 24 %.", thinking="T-plain"),
        ollama_envelope(
            content="Сейчас проверю нагрузку.",
            tool_calls=raw_text_with_call,
            thinking="T-text-call",
        ),
        ollama_envelope(tool_calls=raw_unknown, thinking="T-unknown"),
        ollama_envelope(tool_calls=raw_malformed, thinking="T-malformed"),
        ollama_envelope(tool_calls=raw_string_list_arg, thinking="T-types"),
        ollama_envelope(tool_calls=raw_duplicate_ids, thinking="T-dup"),
    )
    receiver = A03ReceiverDouble()
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=12)
    req = local_agent_input()

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        outcomes = [await client.attempt(req) for _ in range(6)]

    assert len(wire.requests) == 6
    assert all(isinstance(o, Reply) for o in outcomes)
    replies = [o for o in outcomes if isinstance(o, Reply)]
    inspected = [receiver.inspect(r.message) for r in replies]
    assert receiver.executed_count == 0
    assert all(r.elapsed_ns >= 0 for r in replies)

    # 1. Plain text
    assert inspected[0]["content"] == "Загрузка сервера сейчас 24 %."
    assert inspected[0]["reasoning"] == "T-plain"
    assert "T-plain" not in inspected[0]["content"]
    assert inspected[0]["tool_calls"] == []
    assert inspected[0]["invalid_tool_calls"] == []
    assert inspected[0]["raw_calls"] == []

    # 2. Text + tool call (one position represented across tool_calls and ollama_tool_calls -> 1 call)
    assert inspected[1]["content"] == "Сейчас проверю нагрузку."
    assert inspected[1]["reasoning"] == "T-text-call"
    assert inspected[1]["raw_count"] == 1
    assert len(inspected[1]["tool_calls"]) == 1
    assert inspected[1]["tool_calls"][0]["id"] == "call-tc-1"
    assert inspected[1]["invalid_tool_calls"] == []

    # 3. Unknown tool name (preserved with exact bool vs int for A03 rejection)
    assert inspected[2]["raw_count"] == 1
    assert inspected[2]["tool_calls"][0]["name"] == "host.reboot_now"
    assert inspected[2]["tool_calls"][0]["args"]["force"] is True
    assert type(inspected[2]["tool_calls"][0]["args"]["force"]) is bool
    assert inspected[2]["tool_calls"][0]["args"]["delay"] == 1
    assert type(inspected[2]["tool_calls"][0]["args"]["delay"]) is int

    # 4. Malformed arguments -> classified into invalid_tool_calls while raw positions remain intact
    assert inspected[3]["tool_calls"] == []
    assert len(inspected[3]["invalid_tool_calls"]) == 3
    assert inspected[3]["invalid_tool_calls"][0]["name"] == "host.load_profile"
    assert inspected[3]["invalid_tool_calls"][0]["args"] == "{broken"
    assert inspected[3]["invalid_tool_calls"][0]["id"] == "call-bad-json"
    assert inspected[3]["invalid_tool_calls"][1]["args"] == '["cpu"]'
    assert inspected[3]["invalid_tool_calls"][2]["name"] is None
    assert inspected[3]["raw_calls"] == raw_malformed

    # 5. String `'["cpu"]'` stays str (NOT coerced to list), bool vs int & functionName preserved
    args5 = inspected[4]["tool_calls"][0]["args"]
    assert args5["resource"] == '["cpu"]'
    assert type(args5["resource"]) is str
    assert args5["flag_bool"] is True
    assert type(args5["flag_bool"]) is bool
    assert args5["count_int"] == 1
    assert type(args5["count_int"]) is int
    assert args5["functionName"] == "host.load_profile"
    raw_args5 = inspected[4]["raw_calls"][0]["function"]["arguments"]
    assert raw_args5["resource"] == '["cpu"]'
    assert type(raw_args5["resource"]) is str

    # 6. Two positions with identical ID remain TWO distinct calls in exact order
    assert inspected[5]["raw_count"] == 2
    assert len(inspected[5]["tool_calls"]) == 2
    assert [c["id"] for c in inspected[5]["tool_calls"]] == ["dup-id-99", "dup-id-99"]
    assert [c["name"] for c in inspected[5]["tool_calls"]] == [
        "host.now_resources",
        "host.load_profile",
    ]
    assert inspected[5]["raw_calls"] == raw_duplicate_ids


async def test_thinking_isolated_from_content_and_preserved_across_turns() -> None:
    """Invariant 4: thinking stays in additional_kwargs['reasoning_content'], never in content."""
    wire = WireRecorder(
        ollama_envelope(content="Ответ без thinking."),
        ollama_envelope(content="Ответ с thinking.", thinking="SECRET-THINKING-MARKER-42"),
        ollama_envelope(content="Следующий ответ."),
    )
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=5)
    base = orchestrator_input()

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        r_no_think = await client.attempt(base)
        assert isinstance(r_no_think, Reply)
        assert REASONING_CONTENT_KEY not in r_no_think.message.additional_kwargs

        r_think = await client.attempt(base)
        assert isinstance(r_think, Reply)
        assert r_think.message.content == "Ответ с thinking."
        assert "SECRET-THINKING-MARKER-42" not in r_think.message.content
        assert r_think.message.additional_kwargs[REASONING_CONTENT_KEY] == "SECRET-THINKING-MARKER-42"

        next_input = ModelInput(
            messages=(*base.messages, r_think.message, HumanMessage("Уточни подробности")),
            tools=base.tools,
        )
        r_next = await client.attempt(next_input)
        assert isinstance(r_next, Reply)

    payload_next = wire.requests[2].json_payload
    assert payload_next is not None
    assistant_wire = payload_next["messages"][2]
    assert assistant_wire["role"] == "assistant"
    assert assistant_wire["content"] == "Ответ с thinking."
    assert assistant_wire["thinking"] == "SECRET-THINKING-MARKER-42"
    assert "SECRET-THINKING-MARKER-42" not in assistant_wire["content"]


async def test_two_readings_local_then_native_id_and_fresh_assignment() -> None:
    """Acceptance Row 3 (Два чтения): no-ID call, then native-ID call, then fresh assignment."""
    assigned_local_ids = iter(["local-assigned-read-1"])

    wire = WireRecorder(
        # Turn 1: host.now_resources WITHOUT native ID
        ollama_envelope(
            tool_calls=[{"function": {"name": "host.now_resources", "arguments": {}}}],
            thinking="T-read-1",
        ),
        # Turn 2: host.now_resources WITH native ID
        ollama_envelope(
            tool_calls=[
                {
                    "id": "engine-read-2",
                    "function": {"name": "host.now_resources", "arguments": {}},
                }
            ],
            thinking="T-read-2",
        ),
        # Turn 3: agent finishes with answer
        ollama_envelope(
            tool_calls=[
                {
                    "id": "engine-answer-3",
                    "function": {
                        "name": "answer",
                        "arguments": {
                            "text": "В 07:00Z CPU 24 %, в 07:05Z CPU 67 %.",
                        },
                    },
                }
            ],
            thinking="T-answer",
        ),
        # Turn 4: fresh assignment on the SAME server
        ollama_envelope(
            tool_calls=[{"id": "engine-fresh-4", "function": {"name": "host.now_resources", "arguments": {}}}],
            thinking="T-fresh",
        ),
    )

    h02_json_1 = json.dumps(H02_NOW_RESOURCES_1, ensure_ascii=False, separators=(",", ":"))
    h02_json_2 = json.dumps(H02_NOW_RESOURCES_2, ensure_ascii=False, separators=(",", ":"))

    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=21)
    assignment_1_base = local_agent_input(prompt="Проверь нагрузку CPU на web-01 дважды")

    async with OllamaAttempt(
        config,
        transport=wire.transport(),
        local_id_factory=lambda: next(assigned_local_ids),
    ) as client:
        # Turn 1: no native ID -> client assigns local ID once and records origin
        r1 = await client.attempt(assignment_1_base)
        assert isinstance(r1, Reply)
        call1 = r1.message.tool_calls[0]
        local_id_1 = call1["id"]
        assert local_id_1 == "local-assigned-read-1"
        assert is_local_tool_call_id(r1.message, local_id_1) is True
        assert local_tool_call_ids(r1.message) == {local_id_1: 0}
        assert "id" not in r1.message.additional_kwargs[RAW_TOOL_CALLS_KEY][0]

        tool_msg_1 = ToolMessage(
            content=h02_json_1,
            name="host.now_resources",
            tool_call_id=local_id_1,
        )

        # Turn 2: history includes first call + H02 reading 1
        turn2_input = ModelInput(
            messages=(*assignment_1_base.messages, r1.message, tool_msg_1),
            tools=LOCAL_AGENT_TOOLS,
        )
        r2 = await client.attempt(turn2_input)
        assert isinstance(r2, Reply)
        call2 = r2.message.tool_calls[0]
        assert call2["id"] == "engine-read-2"
        assert is_local_tool_call_id(r2.message, "engine-read-2") is False
        assert LOCAL_TOOL_CALL_IDS_KEY not in r2.message.additional_kwargs

        tool_msg_2 = ToolMessage(
            content=h02_json_2,
            name="host.now_resources",
            tool_call_id="engine-read-2",
        )

        # Turn 3: history includes BOTH reading pairs in order
        turn3_input = ModelInput(
            messages=(
                *assignment_1_base.messages,
                r1.message,
                tool_msg_1,
                r2.message,
                tool_msg_2,
            ),
            tools=LOCAL_AGENT_TOOLS,
        )
        r3 = await client.attempt(turn3_input)
        assert isinstance(r3, Reply)

        # Turn 4: new assignment on the SAME server -> starts with empty history
        assignment_2 = local_agent_input(prompt="Проверь доступные службы на web-01")
        r4 = await client.attempt(assignment_2)
        assert isinstance(r4, Reply)

    # Verify Turn 3 wire POST preserves pair order, tool_name, distinct values/timestamps,
    # and second call's native ID WITHOUT substituting first call's local ID on the wire.
    turn3_wire_bytes = wire.requests[2].body
    assert local_id_1.encode("utf-8") not in turn3_wire_bytes
    turn3_payload = wire.requests[2].json_payload
    assert turn3_payload is not None
    msgs3 = turn3_payload["messages"]
    assert [m["role"] for m in msgs3] == ["system", "user", "assistant", "tool", "assistant", "tool"]

    # First pair (engine omitted ID -> no wire id / no wire tool_call_id, correlated by order & tool_name)
    assert msgs3[2]["thinking"] == "T-read-1"
    assert msgs3[2]["tool_calls"] == [{"function": {"name": "host.now_resources", "arguments": {}}}]
    assert "id" not in msgs3[2]["tool_calls"][0]
    assert msgs3[3]["tool_name"] == "host.now_resources"
    assert "tool_call_id" not in msgs3[3]
    assert json.loads(msgs3[3]["content"]) == H02_NOW_RESOURCES_1

    # Second pair (engine issued native ID -> preserved on both assistant & tool wire messages)
    assert msgs3[4]["thinking"] == "T-read-2"
    assert msgs3[4]["tool_calls"] == [
        {"id": "engine-read-2", "function": {"name": "host.now_resources", "arguments": {}}}
    ]
    assert msgs3[5]["tool_name"] == "host.now_resources"
    assert msgs3[5]["tool_call_id"] == "engine-read-2"
    assert json.loads(msgs3[5]["content"]) == H02_NOW_RESOURCES_2

    # Verify Turn 4 (new assignment on same server) starts with completely empty history.
    turn4_wire_bytes = wire.requests[3].body
    turn4_payload = wire.requests[3].json_payload
    assert turn4_payload is not None
    assert [m["role"] for m in turn4_payload["messages"]] == ["system", "user"]
    turn4_text = turn4_wire_bytes.decode("utf-8")
    assert "T-read-1" not in turn4_text
    assert "T-read-2" not in turn4_text
    assert "engine-read-2" not in turn4_text
    assert "2026-10-27T07:00:00Z" not in turn4_text
    assert "2026-10-27T07:05:00Z" not in turn4_text


async def test_mixed_local_and_native_ids_in_single_turn_preserve_origin_on_wire() -> None:
    """Invariant 6 edge case: one turn mixing omitted-ID and native-ID calls keeps exact origins."""
    wire = WireRecorder(
        ollama_envelope(
            tool_calls=[
                {"function": {"name": "host.now_resources", "arguments": {}}},
                {"id": "native-2", "function": {"name": "host.load_profile", "arguments": {}}},
            ],
        ),
        ollama_envelope(content="ok"),
    )
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=8)
    base = local_agent_input()

    async with OllamaAttempt(
        config,
        transport=wire.transport(),
        local_id_factory=lambda: "local-only-0",
    ) as client:
        r1 = await client.attempt(base)
        assert isinstance(r1, Reply)
        assert is_local_tool_call_id(r1.message, "local-only-0") is True
        assert is_local_tool_call_id(r1.message, "native-2") is False

        t0 = ToolMessage(content="{}", name="host.now_resources", tool_call_id="local-only-0")
        t1 = ToolMessage(content="{}", name="host.load_profile", tool_call_id="native-2")
        r2 = await client.attempt(
            ModelInput(messages=(*base.messages, r1.message, t0, t1), tools=base.tools)
        )
        assert isinstance(r2, Reply)

    assert b"local-only-0" not in wire.requests[1].body
    payload = wire.requests[1].json_payload
    assert payload is not None
    assert "tool_call_id" not in payload["messages"][-2]
    assert payload["messages"][-2]["tool_name"] == "host.now_resources"
    assert payload["messages"][-1]["tool_call_id"] == "native-2"
    assert payload["messages"][-1]["tool_name"] == "host.load_profile"


@pytest.mark.parametrize(
    ("case_name", "tool_name", "wire_obj", "expect_temporal_key", "expect_subcode"),
    [
        (
            "success_period_truncated_warnings",
            "host.load_profile",
            H02_LOAD_PROFILE_TRUNCATED,
            "period",
            None,
        ),
        (
            "success_observed_at_truncated_warnings",
            "web.access_excerpt",
            H02_LOG_EXCERPT_OBSERVED,
            "observed_at",
            None,
        ),
        (
            "error_invalid_param",
            "host.load_profile",
            H02_ERR_INVALID_PARAM,
            None,
            None,
        ),
        (
            "error_no_data_for_period",
            "host.load_profile",
            H02_ERR_NO_DATA,
            None,
            None,
        ),
        (
            "error_infra_with_subcode",
            "host.log_excerpt",
            H02_ERR_INFRA,
            None,
            "permission-denied",
        ),
    ],
)
async def test_h02_wrappers_and_domain_errors_preserved_verbatim_in_wire_post(
    case_name: str,
    tool_name: str,
    wire_obj: dict[str, Any],
    expect_temporal_key: str | None,
    expect_subcode: str | None,
) -> None:
    """Acceptance Row 4 (Результат): H02 wrappers & domain errors arrive intact in wire POST."""
    call_id = f"call-{case_name}"
    ai_call = AIMessage(
        content="",
        tool_calls=[{"name": tool_name, "args": {}, "id": call_id, "type": "tool_call"}],
        additional_kwargs={
            RAW_TOOL_CALLS_KEY: [{"id": call_id, "function": {"name": tool_name, "arguments": {}}}],
            REASONING_CONTENT_KEY: f"T-{case_name}",
        },
    )
    serialized_content = json.dumps(wire_obj, ensure_ascii=False, separators=(",", ":"))
    tool_msg = ToolMessage(content=serialized_content, name=tool_name, tool_call_id=call_id)

    wire = WireRecorder(ollama_envelope(content="processed"))
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=33)
    model_input = local_agent_input(extra_messages=(ai_call, tool_msg))

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        outcome = await client.attempt(model_input)
        assert isinstance(outcome, Reply)

    payload = wire.requests[0].json_payload
    assert payload is not None
    sent_tool_msg = payload["messages"][-1]
    assert sent_tool_msg["role"] == "tool"
    assert sent_tool_msg["tool_name"] == tool_name
    assert sent_tool_msg["tool_call_id"] == call_id
    assert sent_tool_msg["content"] == serialized_content

    parsed = json.loads(sent_tool_msg["content"])
    assert parsed == wire_obj

    if expect_temporal_key is not None:
        other_key = "observed_at" if expect_temporal_key == "period" else "period"
        assert expect_temporal_key in parsed
        assert other_key not in parsed
        assert isinstance(parsed["data"], list) and len(parsed["data"]) > 0
        assert isinstance(parsed["warnings"], list) and len(parsed["warnings"]) > 0
        assert parsed["truncated"] is True
    else:
        assert isinstance(parsed["code"], str) and parsed["code"]
        assert isinstance(parsed["comment"], str) and parsed["comment"]
        assert isinstance(parsed["example"], str) and parsed["example"]
        if expect_subcode is not None:
            assert parsed["code"] == "infra"
            assert parsed["subcode"] == expect_subcode
        else:
            assert parsed["code"] in {"invalid-param", "no-data-for-period"}
            assert "subcode" not in parsed


async def test_a02_two_rejected_delegates_preserve_thinking_and_only_latest_diagnostic() -> None:
    """Acceptance Row 5 (Ошибка схемы): two rejected delegates retain T1/T2, only D2 once, 0 fake tools."""
    model_input = two_rejected_delegates_input()
    wire = WireRecorder(
        ollama_envelope(
            tool_calls=[
                {
                    "id": "d3",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "web-01", "prompt": "Замерь CPU"},
                    },
                }
            ],
            thinking="T3",
        )
    )
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=44)

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        outcome = await client.attempt(model_input)
        assert isinstance(outcome, Reply)

    payload = wire.requests[0].json_payload
    assert payload is not None
    msgs = payload["messages"]

    # Exact role sequence: no fake ToolMessage anywhere.
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user", "assistant", "user"]
    assert all(m["role"] != "tool" for m in msgs)
    assert all("tool_calls" not in m for m in msgs)

    # SystemMessage contains D2 strictly once and 0 occurrences of D1.
    system_text = msgs[0]["content"]
    assert system_text.count(DIAGNOSTIC_D2) == 1
    assert system_text.count(DIAGNOSTIC_D1) == 0
    assert "Поле — server-name" not in system_text

    # Both closed rejected-attempt records carry separate T1 and T2 thinking (not in content).
    assert msgs[2]["thinking"] == "T1"
    assert "T1" not in msgs[2]["content"]
    assert json.loads(msgs[2]["content"]) == {
        "arguments": {"prompt": "Замерь CPU", "server-name": 7},
        "count": 1,
        "name": "delegate",
    }
    assert msgs[3]["content"] == GRAPH_REJECTION_MARKER

    assert msgs[4]["thinking"] == "T2"
    assert "T2" not in msgs[4]["content"]
    assert json.loads(msgs[4]["content"]) == {
        "arguments": {"server-name": "web-01"},
        "count": 1,
        "name": "delegate",
    }
    assert msgs[5]["content"] == GRAPH_REJECTION_MARKER


async def test_clarification_after_answer_user_preserves_reply_thinking_and_new_prompt() -> None:
    """Acceptance Row 6 (Уточнение): post-answer-user follow-up preserves reply, thinking & new input."""
    model_input = clarification_after_answer_user_input()
    wire = WireRecorder(
        ollama_envelope(
            tool_calls=[
                {
                    "id": "d-followup",
                    "function": {
                        "name": "delegate",
                        "arguments": {
                            "server-name": "web-01",
                            "prompt": "Собери пики CPU за последние сутки",
                        },
                    },
                }
            ],
            thinking="T_FOLLOWUP",
        )
    )
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=55)

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        outcome = await client.attempt(model_input)
        assert isinstance(outcome, Reply)

    payload = wire.requests[0].json_payload
    assert payload is not None
    msgs = payload["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]

    prev_assistant = msgs[2]
    assert prev_assistant["content"] == (
        "В 10:00 мск разовый замер ОС на web-01 показал загрузку CPU 24 %."
    )
    assert prev_assistant["thinking"] == "T_ANSWER_USER_CPU_24"
    assert "T_ANSWER_USER_CPU_24" not in prev_assistant["content"]
    assert "tool_calls" not in prev_assistant

    new_user = msgs[3]
    assert "А какие пики нагрузки были за последние сутки?" in new_user["content"]


@pytest.mark.parametrize(
    ("step", "expected_kind", "expected_status"),
    [
        (httpx.ConnectError("connection refused"), "network", None),
        (httpx.ReadError("connection reset by peer"), "network", None),
        (httpx.ReadTimeout("read timed out"), "timeout", None),
        (
            httpx.Response(
                307,
                headers={"Location": "http://redirect.invalid/api/chat"},
                text="Temporary Redirect",
            ),
            "http",
            307,
        ),
        (httpx.Response(503, text="Service Unavailable"), "http", 503),
        (httpx.Response(200, content=b""), "protocol", 200),
        (httpx.Response(200, content=b"\xff\xfe"), "protocol", 200),
        (httpx.Response(200, content=b"{not-valid-json"), "protocol", 200),
        (httpx.Response(200, json=["not", "an", "object"]), "protocol", 200),
        (httpx.Response(200, json={"done": False, "message": {"role": "assistant", "content": ""}}), "protocol", 200),
        (
            httpx.Response(
                200,
                json={"done": True, "done_reason": "load", "message": {"role": "assistant", "content": ""}},
            ),
            "protocol",
            200,
        ),
        (
            httpx.Response(
                200,
                json={"done": True, "message": {"role": "user", "content": "wrong role"}},
            ),
            "protocol",
            200,
        ),
        (
            httpx.Response(
                200,
                json={"done": True, "message": {"role": "assistant", "content": "", "tool_calls": "bad"}},
            ),
            "protocol",
            200,
        ),
    ],
)
async def test_transport_failures_single_post_and_status_codes(
    step: Any,
    expected_kind: str,
    expected_status: int | None,
) -> None:
    """Acceptance Row 7 (Сбой обмена): strictly 1 POST, exact Failure.kind/status & monotonic timing."""
    ticks = iter([1_000_000, 3_500_000])
    wire = WireRecorder(step)
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=66)

    async with OllamaAttempt(
        config,
        transport=wire.transport(),
        clock_ns=lambda: next(ticks),
    ) as client:
        outcome = await client.attempt(orchestrator_input())

    assert len(wire.requests) == 1
    assert isinstance(outcome, Failure)
    assert outcome.kind == expected_kind
    assert outcome.status == expected_status
    assert outcome.detail
    assert outcome.elapsed_ns == 2_500_000


async def test_overall_deadline_timeout_stops_slow_response_without_retry() -> None:
    """Acceptance Row 7 / Invariant 7: overall asyncio.timeout aborts slow & trickling body with 1 POST."""
    class TricklingStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"done":true,"message":{"role":"assistant","content":"'
            for _ in range(50):
                await asyncio.sleep(0.02)
                yield b"chunk"
            yield b'"}}'

    def trickling_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=TricklingStream())

    wire = WireRecorder(trickling_handler)
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=67)

    async with OllamaAttempt(
        config,
        timeout_s=0.06,
        http_timeout=httpx.Timeout(10.0),
        transport=wire.transport(),
    ) as client:
        outcome = await client.attempt(orchestrator_input())

    assert len(wire.requests) == 1
    assert isinstance(outcome, Failure)
    assert outcome.kind == "timeout"
    assert outcome.status is None
    assert outcome.elapsed_ns > 0


@pytest.mark.parametrize(
    "bad_input",
    [
        # Unserializable Python object inside tool schema
        ModelInput(
            messages=(SystemMessage("s"), HumanMessage("u")),
            tools=(
                {
                    "type": "function",
                    "function": {
                        "name": "host.bad",
                        "description": "bad",
                        "parameters": {"type": "object", "bad": object()},
                    },
                },
            ),
        ),
        # Non-RFC8259 NaN float inside tool schema
        ModelInput(
            messages=(SystemMessage("s"), HumanMessage("u")),
            tools=(
                {
                    "type": "function",
                    "function": {
                        "name": "host.nan",
                        "description": "nan",
                        "parameters": {"type": "object", "default": float("nan")},
                    },
                },
            ),
        ),
        # Unserializable object inside raw ollama_tool_calls
        ModelInput(
            messages=(
                SystemMessage("s"),
                AIMessage(
                    content="",
                    additional_kwargs={
                        RAW_TOOL_CALLS_KEY: [
                            {"function": {"name": "host.now_resources", "arguments": {"x": {1, 2}}}}
                        ]
                    },
                ),
            ),
            tools=(TOOL_HOST_NOW_RESOURCES,),
        ),
        # Empty messages
        ModelInput(messages=(), tools=(TOOL_HOST_NOW_RESOURCES,)),
        # ToolMessage without tool name
        ModelInput(
            messages=(
                SystemMessage("s"),
                ToolMessage(content="{}", tool_call_id="c1"),
            ),
            tools=(TOOL_HOST_NOW_RESOURCES,),
        ),
        # ToolMessage without tool_call_id
        ModelInput(
            messages=(
                SystemMessage("s"),
                ToolMessage(content="{}", name="host.now_resources", tool_call_id=""),
            ),
            tools=(TOOL_HOST_NOW_RESOURCES,),
        ),
        # Invalid tool entry (not OpenAI function dict)
        ModelInput(
            messages=(SystemMessage("s"), HumanMessage("u")),
            tools=({"not_a_valid_tool": True},),
        ),
    ],
)
async def test_preparation_errors_raise_before_any_post(bad_input: ModelInput) -> None:
    """Acceptance Row 8a (Исключения): serialization/prep errors raise before POST (0 POSTs)."""
    wire = WireRecorder(ollama_envelope(content="must never be called"))
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=77)

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        with pytest.raises(RequestPreparationError) as exc_info:
            await client.attempt(bad_input)

    assert exc_info.value.step == "prepare"
    assert len(wire.requests) == 0


async def test_in_flight_cancellation_aborts_without_retry_and_propagates() -> None:
    """Acceptance Row 8b (Исключения): cancelling in-flight attempt propagates CancelledError, 0 retries."""
    post_started = asyncio.Event()
    release_never = asyncio.Event()

    async def hanging_handler(_request: httpx.Request) -> httpx.Response:
        post_started.set()
        await release_never.wait()
        return httpx.Response(200, json=ollama_envelope(content="unreachable"))

    wire = WireRecorder(hanging_handler, ollama_envelope(content="recovered-after-cancel"))
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=88)

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        task = asyncio.create_task(client.attempt(orchestrator_input()))
        await asyncio.wait_for(post_started.wait(), timeout=2.0)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Strictly 1 POST was started and 0 retries occurred.
        assert len(wire.requests) == 1

        # Slot lock was released cleanly on cancellation, so a fresh attempt succeeds.
        followup = await client.attempt(orchestrator_input())
        assert isinstance(followup, Reply)
        assert followup.message.content == "recovered-after-cancel"
        assert len(wire.requests) == 2


async def test_usage_and_engine_durations_full_partial_and_absent() -> None:
    """Acceptance Row 9 (Метаданные): full, partial (prompt-only, eval-only), absent, and invalid."""
    full_usage = {
        "prompt_eval_count": 1240,
        "eval_count": 85,
        "total_duration": 9_500_000_000,
        "load_duration": 150_000_000,
        "prompt_eval_duration": 4_100_000_000,
        "eval_duration": 5_250_000_000,
    }
    prompt_only_usage = {
        "prompt_eval_count": 900,
        "total_duration": 3_000_000_000,
    }
    eval_only_usage = {
        "eval_count": 42,
        "eval_duration": 1_800_000_000,
    }
    zero_usage = {
        "prompt_eval_count": 0,
        "eval_count": 12,
    }
    bad_bool_usage = {
        "prompt_eval_count": True,
        "eval_count": 10,
    }

    wire = WireRecorder(
        ollama_envelope(content="full", usage=full_usage),
        ollama_envelope(content="prompt-only", usage=prompt_only_usage),
        ollama_envelope(content="eval-only", usage=eval_only_usage),
        ollama_envelope(content="absent"),
        ollama_envelope(content="zero-prompt", usage=zero_usage),
        ollama_envelope(content="bad-bool", usage=bad_bool_usage),
    )
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=99)
    req = ModelInput(messages=(SystemMessage("s"), HumanMessage("u")), tools=(TOOL_HOST_LOAD_PROFILE,))

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        r_full = await client.attempt(req)
        r_prompt = await client.attempt(req)
        r_eval = await client.attempt(req)
        r_absent = await client.attempt(req)
        r_zero = await client.attempt(req)
        r_bad = await client.attempt(req)

    # 1. Full usage + all 4 durations
    assert isinstance(r_full, Reply)
    assert r_full.message.usage_metadata == {
        "input_tokens": 1240,
        "output_tokens": 85,
        "total_tokens": 1325,
    }
    assert extract_engine_metrics(r_full.message) == EngineMetrics(
        prompt_eval_count=1240,
        eval_count=85,
        total_duration=9_500_000_000,
        load_duration=150_000_000,
        prompt_eval_duration=4_100_000_000,
        eval_duration=5_250_000_000,
    )
    for k, expected_v in full_usage.items():
        assert r_full.message.response_metadata[k] == expected_v

    # 2. Partial usage: prompt_eval_count only -> raw preserved, missing NULL, usage_metadata is None!
    assert isinstance(r_prompt, Reply)
    assert r_prompt.message.usage_metadata is None
    assert r_prompt.message.response_metadata["prompt_eval_count"] == 900
    assert r_prompt.message.response_metadata["eval_count"] is None
    assert r_prompt.message.response_metadata["total_duration"] == 3_000_000_000
    assert r_prompt.message.response_metadata["load_duration"] is None
    assert r_prompt.message.response_metadata["prompt_eval_duration"] is None
    assert r_prompt.message.response_metadata["eval_duration"] is None
    assert extract_engine_metrics(r_prompt.message) == EngineMetrics(
        prompt_eval_count=900,
        eval_count=None,
        total_duration=3_000_000_000,
        load_duration=None,
        prompt_eval_duration=None,
        eval_duration=None,
    )

    # 3. Partial usage: eval_count only -> raw preserved, missing NULL, usage_metadata is None!
    assert isinstance(r_eval, Reply)
    assert r_eval.message.usage_metadata is None
    assert r_eval.message.response_metadata["prompt_eval_count"] is None
    assert r_eval.message.response_metadata["eval_count"] == 42
    assert r_eval.message.response_metadata["eval_duration"] == 1_800_000_000
    assert r_eval.message.response_metadata["total_duration"] is None

    # 4. Absent usage -> every metric key is None, usage_metadata is None
    assert isinstance(r_absent, Reply)
    assert r_absent.message.usage_metadata is None
    for key in (*USAGE_COUNT_KEYS, *ENGINE_DURATION_KEYS):
        assert r_absent.message.response_metadata[key] is None
    assert extract_engine_metrics(r_absent.message) == EngineMetrics()

    # 5. Zero prompt_eval_count + valid eval_count is complete usage (0 is a valid non-negative int)
    assert isinstance(r_zero, Reply)
    assert r_zero.message.usage_metadata == {
        "input_tokens": 0,
        "output_tokens": 12,
        "total_tokens": 12,
    }

    # 6. Bool metric value is rejected as protocol error (status=200) rather than coerced to int 1
    assert isinstance(r_bad, Failure)
    assert r_bad.kind == "protocol"
    assert r_bad.status == 200


async def test_manual_scripted_history_without_raw_calls_respects_native_and_local_ids() -> None:
    """History AIMessages without ollama_tool_calls (e.g. scripted/I-4) still obey ID origin rules."""
    ai_native = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "host.load_profile",
                "args": {"resource": '["cpu"]', "flag": True, "count": 1},
                "id": "script-native-1",
                "type": "tool_call",
            }
        ],
        additional_kwargs={REASONING_CONTENT_KEY: "T-script-native"},
    )
    tm_native = ToolMessage(
        content='{"data":[],"observed_at":"2026-10-27T07:00:00Z","warnings":[],"truncated":false}',
        name="host.load_profile",
        tool_call_id="script-native-1",
    )
    ai_local = AIMessage(
        content="",
        tool_calls=[
            {
                "name": "host.now_resources",
                "args": {},
                "id": "local-script-2",
                "type": "tool_call",
            }
        ],
        additional_kwargs={
            REASONING_CONTENT_KEY: "T-script-local",
            LOCAL_TOOL_CALL_IDS_KEY: {"local-script-2": 0},
        },
    )
    tm_local = ToolMessage(
        content='{"data":[],"observed_at":"2026-10-27T07:05:00Z","warnings":[],"truncated":false}',
        name="host.now_resources",
        tool_call_id="local-script-2",
    )

    wire = WireRecorder(ollama_envelope(content="ok"))
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=102)
    req = local_agent_input(extra_messages=(ai_native, tm_native, ai_local, tm_local))

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        outcome = await client.attempt(req)
        assert isinstance(outcome, Reply)

    assert b"local-script-2" not in wire.requests[0].body
    payload = wire.requests[0].json_payload
    assert payload is not None
    msgs = payload["messages"]
    assert msgs[2]["tool_calls"][0]["id"] == "script-native-1"
    assert msgs[2]["tool_calls"][0]["function"]["arguments"]["resource"] == '["cpu"]'
    assert type(msgs[2]["tool_calls"][0]["function"]["arguments"]["flag"]) is bool
    assert msgs[3]["tool_name"] == "host.load_profile"
    assert msgs[3]["tool_call_id"] == "script-native-1"
    assert "id" not in msgs[4]["tool_calls"][0]
    assert msgs[5]["tool_name"] == "host.now_resources"
    assert "tool_call_id" not in msgs[5]


async def test_single_active_generation_slot_serializes_concurrent_attempts() -> None:
    """Invariant 2 (batch=1): concurrent calls serialize on slot and elapsed_ns excludes slot wait."""
    in_flight = 0
    max_in_flight = 0
    first_entered = asyncio.Event()
    allow_first_finish = asyncio.Event()

    async def guarded_handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            if not first_entered.is_set():
                first_entered.set()
                await allow_first_finish.wait()
            return httpx.Response(200, json=ollama_envelope(content="serialized"))
        finally:
            in_flight -= 1

    wire = WireRecorder(guarded_handler, guarded_handler)
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=101)

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        t1 = asyncio.create_task(client.attempt(orchestrator_input()))
        await asyncio.wait_for(first_entered.wait(), timeout=2.0)

        # Start second attempt while first holds the slot; wait 40ms before releasing first.
        t2 = asyncio.create_task(client.attempt(local_agent_input()))
        await asyncio.sleep(0.04)
        assert len(wire.requests) == 1  # Second POST has NOT started while slot is held.

        allow_first_finish.set()
        r1, r2 = await asyncio.gather(t1, t2)

    assert max_in_flight == 1
    assert len(wire.requests) == 2
    assert isinstance(r1, Reply) and isinstance(r2, Reply)
    # First attempt ran >= 40ms; second attempt measured ONLY its own exchange after acquiring slot.
    assert r1.elapsed_ns >= 35_000_000
    assert r2.elapsed_ns < r1.elapsed_ns

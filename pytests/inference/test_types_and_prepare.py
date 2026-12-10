"""Tests for Phase I-1 contract types, request preparation, 4-role byte identity, and SDK baseline."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama

from pytests.inference.fixtures import (
    CLOSED_CHAT_MARKER,
    CURATOR_TOOLS,
    FOREIGN_HOST_FULL_DESC_MARKER,
    INSPECTOR_RAW_PROBE_MARKER,
    INSPECTOR_TOOLS,
    LOCAL_AGENT_TOOLS,
    ORCHESTRATOR_TOOLS,
    SSH_KEY_MARKER,
    TOOL_HOST_LOAD_PROFILE,
    WireRecorder,
    curator_input,
    inspector_input,
    local_agent_input,
    ollama_envelope,
    orchestrator_input,
)
from stackhand.inference import (
    DEFAULT_NUM_CTX,
    DEFAULT_NUM_PREDICT,
    DEFAULT_TEMPERATURE,
    DEFAULT_THINK,
    DEFAULT_TOP_K,
    DEFAULT_TOP_P,
    AttemptClient,
    Failure,
    ModelConfig,
    ModelInput,
    NotSent,
    OllamaAttempt,
    PreparedRequest,
    Reply,
    prepare_request,
)


def test_model_input_accepts_list_and_tuple_and_is_immutable() -> None:
    """Group A (A02) can pass list or tuple sequences; ModelInput freezes them into tuples."""
    msgs_list = [SystemMessage("sys"), HumanMessage("question")]
    tools_list = [TOOL_HOST_LOAD_PROFILE]

    from_list = ModelInput(messages=msgs_list, tools=tools_list)
    from_tuple = ModelInput(messages=tuple(msgs_list), tools=tuple(tools_list))

    assert isinstance(from_list.messages, tuple)
    assert isinstance(from_list.tools, tuple)
    assert from_list == from_tuple

    # Mutating caller's original lists must not mutate ModelInput.
    msgs_list.append(HumanMessage("mutated"))
    tools_list.clear()
    assert len(from_list.messages) == 2
    assert len(from_list.tools) == 1

    # Default empty tools works cleanly.
    no_tools = ModelInput(messages=[HumanMessage("hello")])
    assert no_tools.tools == ()

    with pytest.raises(TypeError):
        ModelInput(messages="not-a-sequence")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        ModelInput(messages=[HumanMessage("ok")], tools="not-a-sequence")  # type: ignore[arg-type]


async def test_contract_types_not_sent_failure_reply() -> None:
    """Contract dataclasses preserve exact fields and AttemptClient protocol is satisfied."""
    overflow = NotSent(reason="context_overflow", input_tokens=57_345, attempts_sent=0)
    assert overflow.reason == "context_overflow"
    assert overflow.input_tokens == 57_345
    assert overflow.attempts_sent == 0

    limit_after_retry = NotSent(reason="model_call_limit", input_tokens=12_000, attempts_sent=1)
    assert limit_after_retry == NotSent("model_call_limit", 12_000, 1)

    fail_http = Failure(kind="http", detail="Service Unavailable", elapsed_ns=1_500, status=503)
    assert fail_http.status == 503
    fail_net = Failure(kind="network", detail="connection reset", elapsed_ns=900)
    assert fail_net.status is None

    reply = Reply(message=AIMessage(content="ok"), elapsed_ns=2_500)
    assert reply.elapsed_ns == 2_500

    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=42)
    assert config.think == DEFAULT_THINK == "low"
    assert config.num_ctx == DEFAULT_NUM_CTX == 65536
    assert config.num_predict == DEFAULT_NUM_PREDICT == 8192
    assert config.temperature == DEFAULT_TEMPERATURE == 1.0
    assert config.top_p == DEFAULT_TOP_P == 0.95
    assert config.top_k == DEFAULT_TOP_K == 20
    assert config.truncate is False

    # Strict config validation catches bad types (including bool passed as int seed).
    with pytest.raises(TypeError):
        ModelConfig(model="stackhand-qwen38-27b:q8", seed=True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        ModelConfig(model="", seed=1)
    with pytest.raises(ValueError):
        ModelConfig(model="stackhand-qwen38-27b:q8", seed=1, num_ctx=0)

    wire = WireRecorder()
    async with OllamaAttempt.for_model(
        "stackhand-qwen38-27b:q8",
        seed=42,
        transport=wire.transport(),
    ) as client:
        assert isinstance(client, AttemptClient)
        assert client.config == config
        assert client.timeout_s == 120.0
    # Calling close() a second time is safely idempotent.
    await client.close()


def test_config_and_seed_are_independent_of_model_input() -> None:
    """Model build options and seed live in ModelConfig, outside stateless ModelInput."""
    model_input = local_agent_input()
    prep_a = prepare_request(
        model_input,
        ModelConfig(model="stackhand-qwen38-27b:q8", seed=11),
    )
    prep_b = prepare_request(
        model_input,
        ModelConfig(model="stackhand-qwen36-35b-a3b:q8", seed=99),
    )

    assert prep_a.model == "stackhand-qwen38-27b:q8"
    assert prep_a.seed == 11
    assert prep_a.payload["model"] == "stackhand-qwen38-27b:q8"
    assert prep_a.payload["options"]["seed"] == 11

    assert prep_b.model == "stackhand-qwen36-35b-a3b:q8"
    assert prep_b.seed == 99
    assert prep_b.payload["model"] == "stackhand-qwen36-35b-a3b:q8"
    assert prep_b.payload["options"]["seed"] == 99

    assert prep_a.payload["messages"] == prep_b.payload["messages"]
    assert prep_a.payload["tools"] == prep_b.payload["tools"]
    assert prep_a.body != prep_b.body


async def test_pinned_sdk_baseline_reproduces_four_loss_modes() -> None:
    """Diagnostic baseline on pinned langchain-ollama 1.2.0 / ollama 0.6.5.

    Reproduces all four raw SDK losses on a minimal two-turn pair so future SDK
    upgrades can verify which boundary fixes remain necessary:
      1. Native engine call ID overwritten with a random UUID.
      2. String argument `'["cpu"]'` silently coerced into Python list `['cpu']`.
      3. Outgoing `ToolMessage` loses `tool_name` on the wire.
      4. Nested `additionalProperties: false` stripped from tool schema on the wire.
    """
    raw_call = {
        "id": "engine-native-7",
        "function": {
            "name": "host.load_profile",
            "arguments": {
                "resource": '["cpu"]',
                "step": "hour",
                "window": {
                    "start": "2026-10-27T00:00:00Z",
                    "end": "2026-10-28T00:00:00Z",
                },
            },
        },
    }
    messages = (
        SystemMessage("Роль локального агента"),
        HumanMessage("Профиль нагрузки CPU за сутки"),
    )

    # Part A: Standard ChatOllama.bind_tools().ainvoke() reproduces all 4 losses.
    sdk_wire = WireRecorder(
        ollama_envelope(tool_calls=[raw_call], thinking="T-sdk"),
        ollama_envelope(content="done"),
    )
    sdk = ChatOllama(
        model="stackhand-qwen38-27b:q8",
        reasoning="low",
        base_url="http://127.0.0.1:11434",
        client_kwargs={"trust_env": False, "follow_redirects": False},
        async_client_kwargs={"transport": sdk_wire.transport()},
    )
    try:
        bound = sdk.bind_tools([TOOL_HOST_LOAD_PROFILE])
        first_sdk = await bound.ainvoke(list(messages), stream=False)
        sdk_call = first_sdk.tool_calls[0]
        sdk_tool_msg = ToolMessage(
            content='{"data":[],"observed_at":"2026-10-27T07:00:00Z","warnings":[],"truncated":false}',
            name="host.load_profile",
            tool_call_id=sdk_call["id"],
        )
        await bound.ainvoke([*messages, first_sdk, sdk_tool_msg], stream=False)
    finally:
        await sdk._async_client.close()
        sdk._client.close()

    # Confirm all 4 pinned-SDK loss modes occurred:
    assert sdk_call["id"] != "engine-native-7"
    assert sdk_call["args"]["resource"] == ["cpu"]
    assert isinstance(sdk_call["args"]["resource"], list)
    assert sdk_wire.requests[1].json_payload is not None
    assert "tool_name" not in sdk_wire.requests[1].json_payload["messages"][-1]
    assert sdk_wire.requests[0].json_payload is not None
    sdk_params = sdk_wire.requests[0].json_payload["tools"][0]["function"]["parameters"]
    assert "additionalProperties" not in sdk_params

    # Part B: Our OllamaAttempt boundary fix preserves all 4 fields verbatim.
    adapter_wire = WireRecorder(
        ollama_envelope(tool_calls=[raw_call], thinking="T-adapter"),
        ollama_envelope(content="done"),
    )
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=7)
    async with OllamaAttempt(config, transport=adapter_wire.transport()) as client:
        first = await client.attempt(ModelInput(messages=messages, tools=(TOOL_HOST_LOAD_PROFILE,)))
        assert isinstance(first, Reply)
        call = first.message.tool_calls[0]
        assert call["id"] == "engine-native-7"
        assert call["args"]["resource"] == '["cpu"]'
        assert type(call["args"]["resource"]) is str

        tool_msg = ToolMessage(
            content='{"data":[],"observed_at":"2026-10-27T07:00:00Z","warnings":[],"truncated":false}',
            name="host.load_profile",
            tool_call_id=call["id"],
        )
        second = await client.attempt(
            ModelInput(
                messages=(*messages, first.message, tool_msg),
                tools=(TOOL_HOST_LOAD_PROFILE,),
            )
        )
        assert isinstance(second, Reply)

    req0 = adapter_wire.requests[0].json_payload
    req1 = adapter_wire.requests[1].json_payload
    assert req0 is not None and req1 is not None
    adapter_params = req0["tools"][0]["function"]["parameters"]
    assert adapter_params["additionalProperties"] is False
    assert adapter_params["properties"]["window"]["additionalProperties"] is False
    assert req1["messages"][-2]["tool_calls"] == [raw_call]
    assert req1["messages"][-1]["tool_name"] == "host.load_profile"
    assert req1["messages"][-1]["tool_call_id"] == "engine-native-7"


@pytest.mark.parametrize(
    ("role_name", "model_input", "expected_tools", "nested_ap_tool_path"),
    [
        (
            "orchestrator",
            orchestrator_input(),
            ORCHESTRATOR_TOOLS,
            ("delegate", ()),
        ),
        (
            "local_agent",
            local_agent_input(),
            LOCAL_AGENT_TOOLS,
            ("host.load_profile", ("properties", "window")),
        ),
        (
            "inspector",
            inspector_input(),
            INSPECTOR_TOOLS,
            ("insp.path_check", ()),
        ),
        (
            "curator",
            curator_input(),
            CURATOR_TOOLS,
            ("confirmation", ("properties", "tags-short-desc")),
        ),
    ],
)
async def test_four_roles_prepared_bytes_match_wire_bytes_and_isolate_secrets(
    role_name: str,
    model_input: ModelInput,
    expected_tools: tuple[dict[str, Any], ...],
    nested_ap_tool_path: tuple[str, tuple[str, ...]],
) -> None:
    """Acceptance Row 1 (Вход): 4 roles compare prepared bytes vs captured HTTP POST bytes."""
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=105)
    standalone_prepared = prepare_request(model_input, config)

    wire = WireRecorder(ollama_envelope(content=f"ok-{role_name}"))
    async with OllamaAttempt(config, transport=wire.transport()) as client:
        client_prepared = client.prepare(model_input)
        assert standalone_prepared.body == client_prepared.body
        assert standalone_prepared.payload == client_prepared.payload

        outcome = await client.attempt(model_input)
        assert isinstance(outcome, Reply)

    assert len(wire.requests) == 1
    captured = wire.requests[0]
    assert captured.method == "POST"
    assert captured.path == "/api/chat"
    assert captured.headers.get("content-type") == "application/json"

    # Exact byte-for-byte identity between local preparation and wire HTTP POST.
    assert captured.body == client_prepared.body == standalone_prepared.body

    payload = captured.json_payload
    assert payload is not None
    assert payload["model"] == "stackhand-qwen38-27b:q8"
    assert payload["think"] == "low"
    assert payload["stream"] is False
    assert payload["truncate"] is False
    assert payload["options"] == {
        "num_ctx": 65536,
        "num_predict": 8192,
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 20,
        "seed": 105,
    }

    # Messages and exact nested tool schemas preserved verbatim.
    assert [m["role"] for m in payload["messages"]] == ["system", "user"]
    assert payload["messages"][0]["content"] == model_input.messages[0].content
    assert payload["messages"][1]["content"] == model_input.messages[1].content
    assert payload["tools"] == list(expected_tools)

    # Explicitly assert additionalProperties: false at top level and nested level.
    tool_name, nested_path = nested_ap_tool_path
    schema_by_name = {t["function"]["name"]: t["function"]["parameters"] for t in payload["tools"]}
    params_obj: dict[str, Any] = schema_by_name[tool_name]
    assert params_obj["additionalProperties"] is False
    cursor = params_obj
    for key in nested_path:
        cursor = cursor[key]
    assert cursor["additionalProperties"] is False

    # No SSH key, no closed chat history, no foreign host full passport, no inspector raw dump.
    wire_text = captured.body.decode("utf-8")
    assert SSH_KEY_MARKER not in wire_text
    assert CLOSED_CHAT_MARKER not in wire_text
    assert FOREIGN_HOST_FULL_DESC_MARKER not in wire_text
    assert INSPECTOR_RAW_PROBE_MARKER not in wire_text


async def test_attempt_prepared_sends_exact_prepared_bytes() -> None:
    """`attempt_prepared` transmits immutable prepared.body bytes even if payload dict is mutated."""
    config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=3)
    model_input = orchestrator_input()
    wire = WireRecorder(ollama_envelope(content="ok"))

    async with OllamaAttempt(config, transport=wire.transport()) as client:
        prepared: PreparedRequest = client.prepare(model_input)
        expected_bytes = bytes(prepared.body)

        # Mutate the detached payload dict after preparation; wire bytes must remain untouched.
        prepared.payload["model"] = "tampered-model"
        prepared.payload["messages"].clear()

        outcome = await client.attempt_prepared(prepared)
        assert isinstance(outcome, Reply)

    assert len(wire.requests) == 1
    assert wire.requests[0].body == expected_bytes
    assert json.loads(wire.requests[0].body)["model"] == "stackhand-qwen38-27b:q8"
    assert isinstance(wire.requests[0].headers, dict)
    assert httpx.Response(200).status_code == 200

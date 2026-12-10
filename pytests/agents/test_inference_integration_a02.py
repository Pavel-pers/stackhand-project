"""Real A02 <-> I-1 integration checks using merged `stackhand.inference.prepare_request`.

Verifies that ModelInput produced by Group A serializes cleanly through Group I's canonical
Ollama `/api/chat` wire preparation (without live Ollama / GPU stand).
"""

from __future__ import annotations

from stackhand.agents import (
    AddGraphState,
    DeliveredReplyEvent,
    ExecutedActionEvent,
    LocalAgentRunState,
    RejectedAttemptEvent,
    WaitResolutionEvent,
    WorkGraphState,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
)
from stackhand.inference import ModelConfig, ModelInput, prepare_request

from .fixtures_h01 import TestHandleCatalog, make_onboarding_form, make_site_record
from .test_context_chronology_a02 import D1_TEXT, D2_TEXT

TEST_CONFIG = ModelConfig(model="stackhand-qwen38-27b:q8", seed=42)


def test_a02_model_inputs_serialize_cleanly_through_real_i01_prepare_request() -> None:
    """All 4 roles' ModelInputs are real stackhand.inference.ModelInput and pass prepare_request."""
    catalog = TestHandleCatalog()

    # 1) Orchestrator with D1/D2 rejections + accepted d3 + reply + delivered reject
    w = WorkGraphState.start(
        thread_id="int-work",
        prompt="Какая загрузка CPU у сайта сейчас?",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    w.quotas.delegate_remaining = 14
    w.record_rejected_attempt(
        RejectedAttemptEvent(
            count=1,
            name="delegate",
            arguments={"server-name": 7, "prompt": "Замерь CPU"},
            thinking="T1",
        ),
        diagnostic=D1_TEXT,
    )
    w.quotas.delegate_remaining = 13
    w.record_rejected_attempt(
        RejectedAttemptEvent(
            count=1,
            name="delegate",
            arguments={"server-name": "NAME-SITE-A"},
            thinking="T2",
        ),
        diagnostic=D2_TEXT,
    )
    w.quotas.delegate_remaining = 12
    w.record_executed_action(
        ExecutedActionEvent(
            call_id="d3",
            name="delegate",
            arguments={"server-name": "NAME-SITE-A", "prompt": "Замерь CPU"},
            result_content="CPU 24 %",
            thinking="T3",
            raw_ollama_tool_calls=(
                {
                    "id": "d3",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "NAME-SITE-A", "prompt": "Замерь CPU"},
                    },
                },
            ),
        )
    )
    w.record_executed_action(
        DeliveredReplyEvent(
            action_name="answer-user",
            text="Загрузка CPU 24 %.",
            thinking="T4",
        )
    )
    w.update_for_new_prompt(
        text="А что с дисками?",
        received_at="2026-10-27T07:05:00Z",
        servers=[make_site_record()],
    )

    orch_input = assemble_orchestrator_input(w, instruction="ORCH")
    assert isinstance(orch_input, ModelInput)
    orch_prepared = prepare_request(orch_input, TEST_CONFIG)
    orch_msgs = orch_prepared.payload["messages"]
    assert [m["role"] for m in orch_msgs] == [
        "system",
        "user",
        "assistant",  # D1 rejected
        "user",       # [Граф] marker
        "assistant",  # D2 rejected
        "user",       # [Граф] marker
        "assistant",  # d3 executed
        "tool",       # d3 result
        "assistant",  # past answer-user plain text
        "user",       # subsequent prompt
    ]
    assert orch_msgs[2]["thinking"] == "T1"
    assert "tool_calls" not in orch_msgs[2]
    assert orch_msgs[4]["thinking"] == "T2"
    assert "tool_calls" not in orch_msgs[4]
    assert orch_msgs[6]["thinking"] == "T3"
    assert orch_msgs[6]["tool_calls"][0]["id"] == "d3"
    assert orch_msgs[7]["tool_name"] == "delegate"
    assert orch_msgs[7]["tool_call_id"] == "d3"
    assert orch_msgs[8]["content"] == "Загрузка CPU 24 %."
    assert orch_msgs[8]["thinking"] == "T4"
    assert "tool_calls" not in orch_msgs[8]
    # Native tool schemas keep additionalProperties: false through prepare_request!
    for tool in orch_prepared.payload["tools"]:
        assert tool["function"]["parameters"]["additionalProperties"] is False

    # 2) Local agent with two host.now_resources calls: first local ID (no engine id), second engine ID
    run = LocalAgentRunState.new_run(
        thread_id="int-work",
        run_id="run-1",
        parent_call_id="d3",
        prompt="Замерь CPU дважды",
        server_record=make_site_record(),
        server_tags=["host", "web"],
    )
    run.record_executed_action(
        ExecutedActionEvent(
            call_id="local-id-1",
            name="host.now_resources",
            arguments={},
            result_content='{"data":[{"cpu_pct":24}],"observed_at":"2026-10-27T07:00:00Z","warnings":[],"truncated":false}',
            thinking="L1",
            raw_ollama_tool_calls=({"function": {"name": "host.now_resources", "arguments": {}}},),
            local_tool_call_ids={"local-id-1": 0},
        )
    )
    run.record_executed_action(
        ExecutedActionEvent(
            call_id="eng-id-2",
            name="host.now_resources",
            arguments={},
            result_content='{"data":[{"cpu_pct":81}],"observed_at":"2026-10-27T07:05:00Z","warnings":[],"truncated":false}',
            thinking="L2",
            raw_ollama_tool_calls=(
                {"id": "eng-id-2", "function": {"name": "host.now_resources", "arguments": {}}},
            ),
        )
    )
    local_input = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=catalog)
    local_prepared = prepare_request(local_input, TEST_CONFIG)
    local_msgs = local_prepared.payload["messages"]
    assert [m["role"] for m in local_msgs] == ["system", "user", "assistant", "tool", "assistant", "tool"]
    # First call omitted engine id -> wire must NOT fabricate tool_call_id, must keep tool_name.
    assert "id" not in local_msgs[2]["tool_calls"][0]
    assert "tool_call_id" not in local_msgs[3]
    assert local_msgs[3]["tool_name"] == "host.now_resources"
    # Second call had engine id -> wire keeps both id and tool_call_id + tool_name.
    assert local_msgs[4]["tool_calls"][0]["id"] == "eng-id-2"
    assert local_msgs[5]["tool_call_id"] == "eng-id-2"
    assert local_msgs[5]["tool_name"] == "host.now_resources"
    assert len(local_prepared.payload["tools"]) == 22  # 20 host+web handles + answer + escalate

    # 3) Inspector and Curator pass prepare_request cleanly with zero SSH key leakage
    add = AddGraphState.from_admitted_form(
        thread_id="int-add",
        form=make_onboarding_form(),
        checklist="1. hardware",
        others=[make_site_record()],
    )
    insp_prepared = prepare_request(
        assemble_inspector_input(add, instruction="INSP", handle_catalog=catalog),
        TEST_CONFIG,
    )
    assert len(insp_prepared.payload["tools"]) == 14
    assert b"SSH-KEY-FORM-C-SECRET" not in insp_prepared.body

    add.handoff_to_curator(
        {"full-desc": "Новый хост", "tags": ["host"], "tags-full-desc": {"host": "Ubuntu"}}
    )
    add.record_curator_resolution(
        WaitResolutionEvent(
            call_id="cur-1",
            action_name="confirmation",
            action_arguments={
                "server-name": "Сервер 1",
                "short-desc": "Тестовый",
                "tags-short-desc": {"host": "Ubuntu"},
            },
            input_kind="remark",
            text="Переименуйте в Сервер 2",
            received_at="2026-10-27T08:00:00Z",
            thinking="C1",
        )
    )
    cur_prepared = prepare_request(
        assemble_curator_input(add, instruction="CUR"),
        TEST_CONFIG,
    )
    assert len(cur_prepared.payload["tools"]) == 3
    assert b"SSH-KEY-FORM-C-SECRET" not in cur_prepared.body
    assert cur_prepared.payload["messages"][-1]["tool_name"] == "confirmation"

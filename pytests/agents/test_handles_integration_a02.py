"""Real A-01 + H-P1 (`stackhand.handles`) + I-1 (`stackhand.inference`) integration checks.

Verifies direct binding of production `stackhand.handles.available`, real `Observation.wire()`
and `HandleError.wire()` payloads, and canonical Ollama `/api/chat` wire preparation through
`stackhand.inference.prepare_request`.
"""

from __future__ import annotations

import json

import pytest

from stackhand.agents import (
    AddGraphState,
    ExecutedActionEvent,
    LocalAgentRunState,
    WorkGraphState,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    build_tools,
)
from stackhand.handles import (
    Observation,
    Window,
    available,
    infra_error,
    invalid_param,
    no_data,
)
from stackhand.inference import ModelConfig, ModelInput, prepare_request

from .fixtures_h01 import make_exchange_record, make_onboarding_form, make_site_record

TEST_CONFIG = ModelConfig(model="stackhand-qwen38-27b:q8", seed=7)


@pytest.mark.parametrize(
    ("tags", "expected_handles"),
    [
        (["host"], 15),
        (["host", "web"], 20),
        (["host", "web/nginx"], 20),
        (["host", "web/apache"], 20),
        (["host", "docker"], 19),
        (["host", "web", "docker"], 24),
        (["host", "unsupported:db", "unsupported:1c"], 15),
        (["host", "web", "unsupported:db", "unsupported:1c"], 20),
    ],
)
def test_real_h01_available_direct_binding_counts_for_local_agent(
    tags: list[str],
    expected_handles: int,
) -> None:
    """Direct passing of `stackhand.handles.available` produces exact H01 handle counts."""
    run = LocalAgentRunState.new_run(
        thread_id="h01-int-work",
        run_id="run-h01-counts",
        parent_call_id="del-h01-counts",
        prompt="Проверь текущее состояние сервера",
        server_record=make_site_record(),
        server_tags=tags,
    )
    model_input = assemble_local_agent_input(
        run,
        instruction="Инструкция локального агента",
        handle_catalog=available,
    )
    assert isinstance(model_input, ModelInput)
    tool_names = [t["function"]["name"] for t in model_input.tools]
    read_handles = [n for n in tool_names if "." in n]
    assert len(read_handles) == expected_handles
    assert tool_names[-2:] == ["answer", "escalate"]
    assert not any(n.startswith("insp.") for n in read_handles)


def test_real_h01_available_inspector_orchestrator_and_curator_boundaries() -> None:
    """Inspector gets all 12 `insp.*` handles; orchestrator & curator get 0 H01 handles."""
    assert available("orchestrator", ["host", "web", "docker"]) == {}
    assert available("curator", ["host", "web", "docker"]) == {}

    orch_state = WorkGraphState.start(
        thread_id="h01-int-orch",
        prompt="Сколько серверов?",
        received_at="2026-12-09T10:00:00Z",
        servers=[make_site_record(), make_exchange_record()],
    )
    orch_input = assemble_orchestrator_input(orch_state, instruction="Инструкция оркестратора")
    assert [t["function"]["name"] for t in orch_input.tools] == [
        "delegate",
        "ask-user",
        "answer-user",
        "reject",
    ]
    assert [t["function"]["name"] for t in build_tools("orchestrator", handle_catalog=available)] == [
        "delegate",
        "ask-user",
        "answer-user",
        "reject",
    ]

    add_state = AddGraphState.from_admitted_form(
        thread_id="h01-int-add",
        form=make_onboarding_form(),
        checklist="Базовый чек-лист осмотра",
        others=[make_site_record()],
    )
    insp_input = assemble_inspector_input(
        add_state,
        instruction="Инструкция инспектора",
        handle_catalog=available,
    )
    insp_tool_names = [t["function"]["name"] for t in insp_input.tools]
    insp_handles = [n for n in insp_tool_names if n.startswith("insp.")]
    assert len(insp_handles) == 12
    assert insp_tool_names[-2:] == ["ask-user", "submit"]
    assert len(insp_tool_names) == 14
    assert not any(n.startswith(("host.", "web.", "docker.")) for n in insp_tool_names)

    insp_prepared = prepare_request(insp_input, TEST_CONFIG)
    assert len(insp_prepared.payload["tools"]) == 14
    assert b"SSH-KEY-FORM-C-SECRET" not in insp_prepared.body

    add_state.handoff_to_curator(
        {
            "full-desc": "Сервер сайта",
            "tags": ["host", "web", "unsupported:db"],
            "tags-full-desc": {
                "host": "Ubuntu 24.04",
                "web": "nginx 1.24",
                "unsupported:db": "PostgreSQL 16",
            },
        }
    )
    cur_input = assemble_curator_input(add_state, instruction="Инструкция куратора")
    assert [t["function"]["name"] for t in cur_input.tools] == ["QA", "confirmation", "deny"]
    assert [t["function"]["name"] for t in build_tools("curator", handle_catalog=available)] == [
        "QA",
        "confirmation",
        "deny",
    ]


def test_real_h02_envelopes_and_h01_schemas_through_real_i01_prepare_request() -> None:
    """Full A02 + H01/H02 + I01 pipeline: Observation/HandleError wire, Window $defs, read==0 determinism."""
    window = Window(start="2026-10-26T07:00:00Z", end="2026-10-27T07:00:00Z")

    obs_now = Observation(
        data=[{"cpu_pct": 24, "top_process": "worker"}],
        observed_at="2026-10-27T07:00:00Z",
        warnings=[],
        truncated=False,
    )
    obs_period = Observation(
        data=[{"hour": "07:00", "avg_pct": 31.5, "p95_pct": 62.0, "max_pct": 74.0}],
        period=window,
        warnings=["Данные доступны только с 2026-10-26T12:00:00Z."],
        truncated=True,
    )
    err_invalid = invalid_param(
        comment="Начало окна должно быть раньше конца.",
        example='{"start":"2026-10-26T07:00:00Z","end":"2026-10-27T07:00:00Z"}',
    )
    err_no_data = no_data(window, earliest="2026-10-28T00:00:00Z")
    err_infra = infra_error(
        subcode="permission-denied",
        comment="Учётка не может прочитать журнал службы.",
        example="Права на чтение выбранного журнала отсутствуют.",
    )

    run = LocalAgentRunState.new_run(
        thread_id="h01-h02-i01",
        run_id="run-h02-1",
        parent_call_id="del-h02-1",
        prompt="Проверь нагрузку CPU, профиль за сутки и ошибки журнала сайта",
        server_record=make_site_record(),
        server_tags=["host", "web", "unsupported:db"],
    )
    events = [
        ExecutedActionEvent(
            call_id="call-now-1",
            name="host.now_resources",
            arguments={},
            result_content=obs_now.wire(),
            thinking="TH-NOW-1",
            raw_ollama_tool_calls=(
                {"id": "call-now-1", "function": {"name": "host.now_resources", "arguments": {}}},
            ),
        ),
        ExecutedActionEvent(
            call_id="call-inv-2",
            name="host.load_profile",
            arguments={
                "resource": "cpu",
                "window": {"start": "2026-10-27T07:00:00Z", "end": "2026-10-26T07:00:00Z"},
                "step": "hour",
            },
            result_content=err_invalid.wire(),
            thinking="TH-INV-2",
            raw_ollama_tool_calls=(
                {
                    "id": "call-inv-2",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-10-27T07:00:00Z",
                                "end": "2026-10-26T07:00:00Z",
                            },
                            "step": "hour",
                        },
                    },
                },
            ),
        ),
        ExecutedActionEvent(
            call_id="call-prof-3",
            name="host.load_profile",
            arguments={
                "resource": "cpu",
                "window": {"start": "2026-10-26T07:00:00Z", "end": "2026-10-27T07:00:00Z"},
                "step": "hour",
            },
            result_content=obs_period.wire(),
            thinking="TH-PROF-3",
            raw_ollama_tool_calls=(
                {
                    "id": "call-prof-3",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-10-26T07:00:00Z",
                                "end": "2026-10-27T07:00:00Z",
                            },
                            "step": "hour",
                        },
                    },
                },
            ),
        ),
        ExecutedActionEvent(
            call_id="call-nodata-4",
            name="web.errors",
            arguments={"window": {"start": "2026-10-26T07:00:00Z", "end": "2026-10-27T07:00:00Z"}},
            result_content=err_no_data.wire(),
            thinking="TH-NODATA-4",
            raw_ollama_tool_calls=(
                {
                    "id": "call-nodata-4",
                    "function": {
                        "name": "web.errors",
                        "arguments": {
                            "window": {
                                "start": "2026-10-26T07:00:00Z",
                                "end": "2026-10-27T07:00:00Z",
                            }
                        },
                    },
                },
            ),
        ),
        ExecutedActionEvent(
            call_id="call-infra-5",
            name="host.log_errors",
            arguments={"unit": "nginx.service"},
            result_content=err_infra.wire(),
            thinking="TH-INFRA-5",
            raw_ollama_tool_calls=(
                {
                    "id": "call-infra-5",
                    "function": {
                        "name": "host.log_errors",
                        "arguments": {"unit": "nginx.service"},
                    },
                },
            ),
        ),
    ]
    for event in events:
        run.record_executed_action(event)

    # Zero remaining reads must keep all 20 host+web handle schemas and stay byte-identical!
    run.quotas.read_remaining = 0

    first_input = assemble_local_agent_input(
        run,
        instruction="Инструкция локального агента",
        handle_catalog=available,
    )
    second_input = assemble_local_agent_input(
        run,
        instruction="Инструкция локального агента",
        handle_catalog=available,
    )
    assert first_input == second_input

    prepared_1 = prepare_request(first_input, TEST_CONFIG)
    prepared_2 = prepare_request(second_input, TEST_CONFIG)
    assert prepared_1.body == prepared_2.body

    # Secret canary must never appear in prepared HTTP bytes.
    assert b"SSH-KEY-SITE-A-SECRET" not in prepared_1.body
    assert 'Осталось попыток — {"read":0}' in prepared_1.payload["messages"][0]["content"]

    # All 20 host+web handles + answer + escalate = 22 tools remain present at read==0.
    wire_tools = prepared_1.payload["tools"]
    assert len(wire_tools) == 22
    by_name = {t["function"]["name"]: t for t in wire_tools}
    for name in ("host.load_profile", "web.errors", "host.log_errors"):
        params = by_name[name]["function"]["parameters"]
        assert params["additionalProperties"] is False
        win_prop = params["properties"]["window"]
        if "$ref" in win_prop:
            win_schema = params["$defs"]["Window"]
        elif "anyOf" in win_prop:
            branch = next(b for b in win_prop["anyOf"] if b.get("type") != "null")
            win_schema = params["$defs"]["Window"] if "$ref" in branch else branch
        else:
            win_schema = win_prop
        assert win_schema["additionalProperties"] is False
        assert win_schema["required"] == ["start", "end"]

    # Every ToolMessage in prepared HTTP JSON preserves wire payload, tool_name, and tool_call_id.
    wire_msgs = prepared_1.payload["messages"]
    tool_msgs = [m for m in wire_msgs if m["role"] == "tool"]
    assert len(tool_msgs) == 5
    expected_pairs = [
        ("call-now-1", "host.now_resources", obs_now.wire()),
        ("call-inv-2", "host.load_profile", err_invalid.wire()),
        ("call-prof-3", "host.load_profile", obs_period.wire()),
        ("call-nodata-4", "web.errors", err_no_data.wire()),
        ("call-infra-5", "host.log_errors", err_infra.wire()),
    ]
    for wire_tool_msg, (exp_id, exp_name, exp_content) in zip(
        tool_msgs, expected_pairs, strict=True
    ):
        assert wire_tool_msg["tool_call_id"] == exp_id
        assert wire_tool_msg["tool_name"] == exp_name
        assert wire_tool_msg["content"] == exp_content

    # Spot-check parsed JSON structure of errors inside wire messages.
    parsed_invalid = json.loads(tool_msgs[1]["content"])
    assert parsed_invalid["code"] == "invalid-param"
    assert "subcode" not in parsed_invalid
    parsed_no_data = json.loads(tool_msgs[3]["content"])
    assert parsed_no_data["code"] == "no-data-for-period"
    assert "subcode" not in parsed_no_data
    parsed_infra = json.loads(tool_msgs[4]["content"])
    assert parsed_infra["code"] == "infra"
    assert parsed_infra["subcode"] == "permission-denied"

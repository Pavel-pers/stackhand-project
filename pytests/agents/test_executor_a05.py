"""A05 tests: Unified executor, CPU 3-turn benchmark, quotas, failure streaks, special transitions.

Covers A-02 check table rows 6, 7, 9, 10, 11, 12, 13, 14, plus async execution, cancellation,
model-call ceiling handling, and resume without secondary quota deduction.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from stackhand.agents import (
    REJECTED_ACTION_MARKER,
    ActionExecutionRequest,
    AddGraphState,
    ConsecutiveFailures,
    ExecutedActionEvent,
    InMemoryDispatchEventSink,
    InspectorArtifact,
    LocalAgentRunState,
    RejectedAttemptEvent,
    TurnMetadata,
    WorkGraphState,
    adispatch_turn,
    apply_delegate_result,
    apply_wait_resolution,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    available_actions_for_state,
    build_tools,
    dispatch_turn,
)
from stackhand.handles import (
    HANDLES_BY_NAME,
    Arguments,
    Observation,
    Window,
    available,
    infra_error,
    no_data,
    validate_handle_arguments,
)
from stackhand.inference import Reply, decode_ollama_reply

from .fixtures_h01 import make_onboarding_form, make_site_record


def _ollama_reply(
    *,
    content: str = "",
    tool_calls: list[Any] | None = None,
    thinking: str | None = None,
) -> Reply:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if thinking is not None:
        msg["thinking"] = thinking
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    return Reply(
        message=decode_ollama_reply(
            {
                "model": "stackhand-qwen38-27b:q8",
                "done": True,
                "done_reason": "stop",
                "message": msg,
            }
        ),
        elapsed_ns=15_000,
    )


# ---------------------------------------------------------------------------
# Check Row 6: End-to-End 3-Turn CPU Profile Benchmark (Real H01/H02 validation & envelopes!)
# ---------------------------------------------------------------------------


def test_row6_cpu_profile_three_turn_benchmark_end_to_end() -> None:
    """Row 6: host.load_profile CPU 2026-10-27 UTC -> 1/0 (19), 1/1 invalid-param (18), 1/1 ok (17)."""
    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    work_session = WorkGraphState.start(
        thread_id="cpu-sess",
        prompt="Почасовой профиль CPU за 27 октября 2026 года по UTC",
        received_at="2026-10-28T09:00:00Z",
        servers=[make_site_record()],
    )
    run = LocalAgentRunState.new_run(
        thread_id="cpu-sess",
        run_id="run-cpu-1",
        parent_call_id="del-cpu-1",
        prompt="Собери почасовой профиль CPU за 27 октября 2026 года по UTC.",
        server_record=make_site_record(),
        server_tags=("host",),
        server_id="srv-site-a",
    )
    sink = InMemoryDispatchEventSink()
    h_invocations: list[ActionExecutionRequest] = []

    def handle_executor(req: ActionExecutionRequest) -> Any:
        h_invocations.append(req)
        assert req.name == "host.load_profile"
        assert isinstance(req.parsed_model, Arguments)
        # Real H02 semantic check!
        err = validate_handle_arguments(req.name, req.parsed_model)
        if err is not None:
            return err
        return Observation(
            data=[
                {"hour_utc": "00:00", "avg_pct": 18.2, "p95_pct": 24.0, "max_pct": 31.5},
                {"hour_utc": "01:00", "avg_pct": 21.4, "p95_pct": 29.1, "max_pct": 38.0},
            ],
            period=Window(start="2026-10-27T00:00:00Z", end="2026-10-28T00:00:00Z"),
            warnings=["Частичное покрытие: данные доступны с 2026-10-27T00:00:00Z по 2026-10-27T18:00:00Z."],
            truncated=True,
        )

    # Turn 1: window.start is an array -> 1/0, remaining=19, (1,0), 0 handle calls
    dec1 = dispatch_turn(
        _ollama_reply(
            tool_calls=[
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
            ],
            thinking="T1-bad-start",
        ),
        state=run,
        session_state=work_session,
        tools=tools,
        executor=handle_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-cpu-1"),
    )
    assert dec1.kind == "retry"
    assert (dec1.fmt_json, dec1.fmt_schema, dec1.format_valid, dec1.executed) == (
        True,
        False,
        False,
        False,
    )
    assert run.quotas.read_remaining == 19
    assert work_session.consecutive_failures.as_tuple() == (1, 0)
    assert len(h_invocations) == 0
    assert dec1.diagnostic is not None
    assert "Поле — window.start" in dec1.diagnostic
    assert "Причина — ожидается string, получено array." in dec1.diagnostic
    assert sink.validation_for("mc-cpu-1") is not None
    assert sink.validation_for("mc-cpu-1").format_valid is False  # type: ignore[union-attr]

    # Verify next ModelInput carries active diagnostic + closed rejected attempt (0 ToolMessages)
    mi2 = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=available)
    assert isinstance(mi2.messages[0], SystemMessage)
    assert "Поле — window.start" in str(mi2.messages[0].content)
    assert not any(isinstance(m, ToolMessage) for m in mi2.messages)

    # Turn 2: swapped bounds (28 Oct -> 27 Oct) -> 1/1, remaining=18, (0,0), handle returns invalid-param!
    dec2 = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "r2",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-10-28T00:00:00Z",
                                "end": "2026-10-27T00:00:00Z",
                            },
                            "step": "hour",
                        },
                    },
                }
            ],
            thinking="T2-swapped",
        ),
        state=run,
        session_state=work_session,
        tools=tools,
        executor=handle_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t2", model_call_id="mc-cpu-2"),
    )
    assert dec2.kind == "continue"
    assert (dec2.fmt_json, dec2.fmt_schema, dec2.format_valid, dec2.executed) == (
        True,
        True,
        True,
        True,
    )
    assert run.quotas.read_remaining == 18
    assert work_session.consecutive_failures.as_tuple() == (0, 0)
    assert run.active_diagnostic is None  # diagnostic cleared upon execution!
    assert len(h_invocations) == 1
    assert dec2.tool_message is not None
    assert dec2.tool_message.tool_call_id == "r2"
    err_obj = json.loads(str(dec2.tool_message.content))
    assert err_obj == {
        "code": "invalid-param",
        "comment": "Начало окна должно быть раньше конца.",
        "example": "start=2026-10-27T00:00:00Z, end=2026-10-28T00:00:00Z",
    }

    # Turn 3: valid bounds (27 Oct -> 28 Oct) -> 1/1, remaining=17, (0,0), Observation returned!
    dec3 = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "r3",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                            "step": "hour",
                        },
                    },
                }
            ],
            thinking="T3-valid",
        ),
        state=run,
        session_state=work_session,
        tools=tools,
        executor=handle_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t3", model_call_id="mc-cpu-3"),
    )
    assert dec3.kind == "continue"
    assert (dec3.fmt_json, dec3.fmt_schema, dec3.format_valid, dec3.executed) == (
        True,
        True,
        True,
        True,
    )
    assert run.quotas.read_remaining == 17
    assert work_session.consecutive_failures.as_tuple() == (0, 0)
    assert len(h_invocations) == 2
    assert dec3.tool_message is not None and dec3.tool_message.tool_call_id == "r3"
    obs_obj = json.loads(str(dec3.tool_message.content))
    assert obs_obj["period"] == {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"}
    assert len(obs_obj["warnings"]) == 1
    assert obs_obj["truncated"] is True

    # Verify full assembled history after 3rd action: 1 rejected + 2 executed ToolMessages with IDs r2, r3
    mi4 = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=available)
    tool_msgs = [m for m in mi4.messages if isinstance(m, ToolMessage)]
    assert [tm.tool_call_id for tm in tool_msgs] == ["r2", "r3"]
    assert "Поле — window.start" not in str(mi4.messages[0].content)
    assert len(sink.by_kind("tool.rejected")) == 1
    assert len(sink.by_kind("tool.finished")) == 2


# ---------------------------------------------------------------------------
# Check Row 7: Depth-first property order (window.start before window.end)
# ---------------------------------------------------------------------------


def test_row7_depth_first_property_order_window_start_then_end() -> None:
    """Row 7: start=array & end missing -> window.start first, then window.end; 2 rejections, 1 diag, 0 ToolMessage."""
    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    run = LocalAgentRunState.new_run(
        thread_id="r7",
        run_id="run-r7",
        parent_call_id="del-r7",
        prompt="Профиль CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )

    # Attempt 1: start is array, end is missing -> window.start selected first!
    dec1 = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "r7-1",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {"start": ["2026-10-27T00:00:00Z"]},
                            "step": "hour",
                        },
                    },
                }
            ],
            thinking="T1",
        ),
        state=run,
        tools=tools,
    )
    assert dec1.kind == "retry"
    assert dec1.problem is not None and dec1.problem.path == "window.start"
    assert dec1.diagnostic is not None
    assert "Поле — window.start\nПричина — ожидается string, получено array." in dec1.diagnostic

    # Attempt 2: start fixed, end still missing -> window.end selected!
    dec2 = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "r7-2",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {"start": "2026-10-27T00:00:00Z"},
                            "step": "hour",
                        },
                    },
                }
            ],
            thinking="T2",
        ),
        state=run,
        tools=tools,
        consecutive_failures=dec1.consecutive_failures,
    )
    assert dec2.kind == "retry"
    assert dec2.problem is not None and dec2.problem.path == "window.end"
    assert dec2.diagnostic is not None
    assert "Поле — window.end\nПричина — отсутствует обязательное поле." in dec2.diagnostic

    # History has 2 rejected records, SystemMessage has ONLY the 2nd diagnostic, 0 ToolMessages
    assert len(run.history) == 2
    assert all(isinstance(ev, RejectedAttemptEvent) for ev in run.history)
    mi = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=available)
    sys_text = str(mi.messages[0].content)
    assert sys_text.count("Предыдущий ход отклонён. Действие не исполнено.") == 1
    assert "Поле — window.end" in sys_text
    assert "Поле — window.start" not in sys_text
    assert not any(isinstance(m, ToolMessage) for m in mi.messages)
    rejection_humans = [
        m for m in mi.messages[2:] if isinstance(m, HumanMessage) and str(m.content).startswith(REJECTED_ACTION_MARKER)
    ]
    assert len(rejection_humans) == 2
    assert rejection_humans[0].content == REJECTED_ACTION_MARKER
    assert "Поле — window.end" in str(rejection_humans[1].content)
    assert "Поле — window.start" not in "\n".join(str(m.content) for m in mi.messages)
    assert "Схема аргументов —" not in str(rejection_humans[1].content)


# ---------------------------------------------------------------------------
# Check Row 9: resource="other" + extra key -> enum first, then arguments[extra:1] without leaking key
# ---------------------------------------------------------------------------


def test_row9_enum_before_extra_key_and_extra_key_redaction() -> None:
    """Row 9: declared enum error precedes extra key; extra key name never enters diagnostic."""
    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    run = LocalAgentRunState.new_run(
        thread_id="r9",
        run_id="run-r9",
        parent_call_id="del-r9",
        prompt="Профиль CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    secret_extra_key = "forbidden_debug_token_42"

    # Attempt 1: resource="other" AND extra key -> enum violation on resource first!
    dec1 = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "r9-1",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "other",
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                            "step": "hour",
                            secret_extra_key: "secret-val",
                        },
                    },
                }
            ]
        ),
        state=run,
        tools=tools,
    )
    assert dec1.kind == "retry"
    assert dec1.diagnostic is not None
    assert "Поле — resource" in dec1.diagnostic
    assert 'Причина — допустимые значения — ["cpu","mem","gpu","disk_io"].' in dec1.diagnostic
    assert secret_extra_key not in dec1.diagnostic

    # Attempt 2: fix resource="cpu", keep extra key -> arguments[extra:1], extra key NOT leaked!
    dec2 = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "r9-2",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-10-27T00:00:00Z",
                                "end": "2026-10-28T00:00:00Z",
                            },
                            "step": "hour",
                            secret_extra_key: "secret-val",
                        },
                    },
                }
            ]
        ),
        state=run,
        tools=tools,
        consecutive_failures=dec1.consecutive_failures,
    )
    assert dec2.kind == "retry"
    assert dec2.diagnostic is not None
    assert "Поле — arguments[extra:1]" in dec2.diagnostic
    assert "Причина — передано лишнее поле." in dec2.diagnostic
    assert secret_extra_key not in dec2.diagnostic
    assert "secret-val" not in dec2.diagnostic


# ---------------------------------------------------------------------------
# Check Row 10: confirmation missing `web` (schema-required 1/0 vs artifact-only 1/1)
# ---------------------------------------------------------------------------


def test_row10_confirmation_missing_web_schema_vs_artifact() -> None:
    """Row 10: missing `web` in confirmation -> 1/0 if schema requires it, 1/1 if only artifact requires it."""
    artifact = InspectorArtifact(
        full_desc="Сервер сайта",
        tags=("host", "web"),
        tags_full_desc={"host": "Ubuntu 24.04", "web": "Nginx 1.24"},
    )
    missing_web_call = _ollama_reply(
        tool_calls=[
            {
                "id": "conf-1",
                "function": {
                    "name": "confirmation",
                    "arguments": {
                        "short-desc": "Сервер портала",
                        "server-name": "web-01",
                        "tags-short-desc": {"host": "Ubuntu 24.04"},
                    },
                },
            }
        ]
    )

    # 10a. Transmitted schema explicitly requires 'web' -> 1/0 (`missing`), 1 deduction, no card/wait_id
    state_a = AddGraphState.from_admitted_form(
        thread_id="r10-a",
        form=make_onboarding_form(),
        checklist="Чек-лист",
    )
    state_a.handoff_to_curator(artifact)
    schema_requiring_web = list(build_tools("curator"))
    for tool in schema_requiring_web:
        if tool["function"]["name"] == "confirmation":
            tool["function"]["parameters"] = {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "short-desc": {"type": "string", "minLength": 1},
                    "server-name": {"type": "string", "minLength": 1},
                    "tags-short-desc": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "host": {"type": "string", "minLength": 1},
                            "web": {"type": "string", "minLength": 1},
                        },
                        "required": ["host", "web"],
                    },
                },
                "required": ["short-desc", "server-name", "tags-short-desc"],
            }
    dec_a = dispatch_turn(missing_web_call, state=state_a, tools=schema_requiring_web)
    assert dec_a.kind == "retry"
    assert (dec_a.fmt_json, dec_a.fmt_schema, dec_a.format_valid, dec_a.executed) == (
        True,
        False,
        False,
        False,
    )
    assert dec_a.quota_deducted is True
    assert state_a.curator_quotas.confirmation_remaining == 2
    assert state_a.curator_quotas.shown_cards == 0
    assert state_a.current_card is None
    assert state_a.wait is None
    assert dec_a.card is None
    assert dec_a.problem is not None
    assert dec_a.problem.path == "tags-short-desc.web"
    assert dec_a.problem.cause == "отсутствует обязательное поле."

    # 10b. Standard general map schema -> schema passes (1/1), artifact check fails, 1 deduction, no card/wait_id
    state_b = AddGraphState.from_admitted_form(
        thread_id="r10-b",
        form=make_onboarding_form(),
        checklist="Чек-лист",
    )
    state_b.handoff_to_curator(artifact)
    general_tools = build_tools("curator")
    dec_b = dispatch_turn(missing_web_call, state=state_b, tools=general_tools)
    assert dec_b.kind == "retry"
    assert (dec_b.fmt_json, dec_b.fmt_schema, dec_b.format_valid, dec_b.executed) == (
        True,
        True,
        True,
        False,
    )
    assert dec_b.quota_deducted is True
    assert state_b.curator_quotas.confirmation_remaining == 2
    assert state_b.curator_quotas.shown_cards == 0
    assert state_b.current_card is None
    assert state_b.wait is None
    assert dec_b.card is None
    assert dec_b.problem is not None
    assert dec_b.problem.path == "tags-short-desc.web"
    assert dec_b.problem.cause == "для тега отсутствует описание."


# ---------------------------------------------------------------------------
# Check Row 11: Streaks (1,0), (2,0), (0,1), (1,0) + 3 invalid -> internal_error + 10 quota -> tool_limit
# ---------------------------------------------------------------------------


def test_row11_failure_streaks_and_terminal_3_invalid_and_10_quota() -> None:
    """Row 11: streak alternation (1,0)->(2,0)->(0,1)->(1,0), 3rd invalid->internal_error, 10th quota->tool_limit."""
    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)

    # Part A: 0 reads remaining -> invalid, invalid, valid read (quota refusal), invalid
    sess = WorkGraphState.start(
        thread_id="r11-a",
        prompt="CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    run = LocalAgentRunState.new_run(
        thread_id="r11-a",
        run_id="run-11a",
        parent_call_id="del-11a",
        prompt="CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    run.quotas.read_remaining = 0

    invalid_reply = _ollama_reply(content="Просто текст без вызова")
    valid_read_reply = _ollama_reply(
        tool_calls=[{"id": "q1", "function": {"name": "host.now_resources", "arguments": {}}}]
    )

    d1 = dispatch_turn(invalid_reply, state=run, session_state=sess, tools=tools)
    assert d1.kind == "retry"
    assert sess.consecutive_failures.as_tuple() == (1, 0)
    assert d1.available_actions == ("answer", "escalate")

    d2 = dispatch_turn(invalid_reply, state=run, session_state=sess, tools=tools)
    assert d2.kind == "retry"
    assert sess.consecutive_failures.as_tuple() == (2, 0)
    assert d2.available_actions == ("answer", "escalate")

    d3 = dispatch_turn(valid_read_reply, state=run, session_state=sess, tools=tools)
    assert d3.kind == "retry"
    assert d3.format_valid is True and d3.executed is False
    assert sess.consecutive_failures.as_tuple() == (0, 1)
    assert d3.available_actions == ("answer", "escalate")

    # Even an invalid call to a read handle at 0 remaining increments H (NOT K) and never drops below 0
    invalid_handle = _ollama_reply(
        tool_calls=[
            {"id": "inv-h", "function": {"name": "host.now_resources", "arguments": {"extra": 1}}}
        ]
    )
    d4 = dispatch_turn(invalid_handle, state=run, session_state=sess, tools=tools)
    assert d4.kind == "retry"
    assert sess.consecutive_failures.as_tuple() == (1, 0)
    assert run.quotas.read_remaining == 0

    # Part B: 3 consecutive invalid turns -> internal_error on 3rd, no diagnostic
    sess_b = WorkGraphState.start(
        thread_id="r11-b",
        prompt="CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    run_b = LocalAgentRunState.new_run(
        thread_id="r11-b",
        run_id="run-11b",
        parent_call_id="del-11b",
        prompt="CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    for step in (1, 2):
        dec = dispatch_turn(invalid_reply, state=run_b, session_state=sess_b, tools=tools)
        assert dec.kind == "retry"
        assert sess_b.consecutive_failures.as_tuple() == (step, 0)
    dec_3 = dispatch_turn(invalid_reply, state=run_b, session_state=sess_b, tools=tools)
    assert dec_3.kind == "close"
    assert dec_3.close_reason == "internal_error"
    assert dec_3.diagnostic is None
    assert sess_b.closed_reason == "internal_error"
    assert sess_b.consecutive_failures.as_tuple() == (3, 0)

    # Part C: 10 consecutive quota refusals -> tool_limit on 10th, no diagnostic
    sess_c = WorkGraphState.start(
        thread_id="r11-c",
        prompt="CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    run_c = LocalAgentRunState.new_run(
        thread_id="r11-c",
        run_id="run-11c",
        parent_call_id="del-11c",
        prompt="CPU",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    run_c.quotas.read_remaining = 0
    for step in range(1, 10):
        dec = dispatch_turn(valid_read_reply, state=run_c, session_state=sess_c, tools=tools)
        assert dec.kind == "retry"
        assert sess_c.consecutive_failures.as_tuple() == (0, step)
    dec_10 = dispatch_turn(valid_read_reply, state=run_c, session_state=sess_c, tools=tools)
    assert dec_10.kind == "close"
    assert dec_10.close_reason == "tool_limit"
    assert dec_10.diagnostic is None
    assert sess_c.closed_reason == "tool_limit"
    assert sess_c.consecutive_failures.as_tuple() == (0, 10)


# ---------------------------------------------------------------------------
# Check Row 12: Handle returns no-data-for-period, infra/timeout, or raises Python exception
# ---------------------------------------------------------------------------


def test_row12_handle_errors_vs_python_exception() -> None:
    """Row 12: no-data-for-period & infra/timeout saved verbatim with (0,0); exception -> system.error + internal_error."""
    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    sess = WorkGraphState.start(
        thread_id="r12",
        prompt="CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    sess.consecutive_failures = ConsecutiveFailures(2, 0)
    run = LocalAgentRunState.new_run(
        thread_id="r12",
        run_id="run-12",
        parent_call_id="del-12",
        prompt="CPU за сентябрь",
        server_record=make_site_record(),
        server_tags=("host",),
    )
    run.set_diagnostic("Старая диагностика")
    sink = InMemoryDispatchEventSink()

    # 12a. no-data-for-period -> executed=True, saved verbatim in ToolMessage, streaks reset to (0,0)
    nodata_err = no_data(
        Window(start="2026-09-01T00:00:00Z", end="2026-10-01T00:00:00Z"),
        earliest="2026-10-08T00:00:00Z",
    )
    dec_nd = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "nd-1",
                    "function": {
                        "name": "host.load_profile",
                        "arguments": {
                            "resource": "cpu",
                            "window": {
                                "start": "2026-09-01T00:00:00Z",
                                "end": "2026-10-01T00:00:00Z",
                            },
                            "step": "day",
                        },
                    },
                }
            ]
        ),
        state=run,
        session_state=sess,
        tools=tools,
        executor=lambda _req: nodata_err,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-nd"),
    )
    assert dec_nd.kind == "continue"
    assert dec_nd.executed is True and dec_nd.format_valid is True
    assert sess.consecutive_failures.as_tuple() == (0, 0)
    assert run.active_diagnostic is None
    assert dec_nd.tool_message is not None
    assert dec_nd.tool_message.content == nodata_err.wire()
    assert sink.by_kind("tool.finished")[-1].payload["outcome"] == "error"
    assert sink.by_kind("tool.finished")[-1].payload["error"]["code"] == "no-data-for-period"

    # 12b. infra/timeout -> executed=True, saved verbatim in ToolMessage, streaks reset to (0,0)
    sess.consecutive_failures = ConsecutiveFailures(0, 5)
    timeout_err = infra_error(
        "timeout",
        "Превышен таймаут чтения 30 с.",
        "Эскалируйте ошибку infra оркестратору без повторного чтения.",
    )
    dec_to = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "to-1", "function": {"name": "host.now_resources", "arguments": {}}}]
        ),
        state=run,
        session_state=sess,
        tools=tools,
        executor=lambda _req: timeout_err,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t2", model_call_id="mc-to"),
    )
    assert dec_to.kind == "continue"
    assert dec_to.executed is True and dec_to.format_valid is True
    assert sess.consecutive_failures.as_tuple() == (0, 0)
    assert dec_to.tool_message is not None
    assert json.loads(str(dec_to.tool_message.content))["subcode"] == "timeout"

    # 12c. Unexpected Python exception -> system.error + internal_error, NO ToolMessage, no secret leak!
    history_before = len(run.history)

    def crashing_executor(_req: ActionExecutionRequest) -> Any:
        raise RuntimeError(
            "Database crash with -----BEGIN OPENSSH PRIVATE KEY-----\nSECRET\n-----END OPENSSH PRIVATE KEY-----"
        )

    dec_exc = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "boom-1", "function": {"name": "host.now_resources", "arguments": {}}}]
        ),
        state=run,
        session_state=sess,
        tools=tools,
        executor=crashing_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t3", model_call_id="mc-boom"),
    )
    assert dec_exc.kind == "close"
    assert dec_exc.close_reason == "internal_error"
    assert dec_exc.executed is False
    assert dec_exc.tool_message is None
    assert sess.closed_reason == "internal_error"
    assert len(run.history) == history_before  # NO ToolMessage added on Python exception!
    assert run.active_diagnostic is None
    sys_errs = sink.by_kind("system.error")
    assert len(sys_errs) == 1
    assert sys_errs[0].payload["step"] == "execute:host.now_resources"
    assert sys_errs[0].payload["exception_type"] == "RuntimeError"
    assert "BEGIN OPENSSH PRIVATE KEY" not in sys_errs[0].payload["detail"]


# ---------------------------------------------------------------------------
# Check Row 13: Orchestrator quotas (16th delegate, 8th ask-user, 3rd reply, 1 invalid + 2 delivered, available=[])
# ---------------------------------------------------------------------------


def test_row13_orchestrator_quotas_question_limit_answer_limit_and_empty_available() -> None:
    """Row 13: 16th delegate refusal, 8th ask-user question_limit, 3rd reply answer_limit, 1 invalid+2 delivered != answer_limit, available=[]."""
    tools = build_tools("orchestrator")

    # 13a. 16th delegate (delegate_remaining == 0) -> normal quota refusal
    w_del = WorkGraphState.start(
        thread_id="r13-del",
        prompt="Опроси сервер",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    w_del.quotas.delegate_remaining = 0
    dec_del = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "d16",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                    },
                }
            ]
        ),
        state=w_del,
        tools=tools,
    )
    assert dec_del.kind == "retry"
    assert dec_del.format_valid is True and dec_del.executed is False
    assert w_del.consecutive_failures.as_tuple() == (0, 1)
    assert dec_del.available_actions == ("answer-user", "ask-user", "reject")

    # 13b. 8th valid ask-user (ask_user_remaining == 0) -> question_limit BEFORE showing
    w_q = WorkGraphState.start(
        thread_id="r13-q",
        prompt="Уточни",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    w_q.quotas.ask_user_remaining = 0
    dec_q = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {"id": "q8", "function": {"name": "ask-user", "arguments": {"question": "Какой порт?"}}}
            ]
        ),
        state=w_q,
        tools=tools,
    )
    assert dec_q.kind == "close"
    assert dec_q.close_reason == "question_limit"
    assert dec_q.format_valid is True and dec_q.executed is False
    assert dec_q.wait_kind is None
    assert w_q.wait is None
    assert w_q.closed_reason == "question_limit"

    # 13c. Two answer-user + one reject -> 3rd reply delivered whole, THEN answer_limit
    w_ans = WorkGraphState.start(
        thread_id="r13-ans",
        prompt="Вопросы",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    for i, text in enumerate(("Ответ 1", "Ответ 2"), start=1):
        dec = dispatch_turn(
            _ollama_reply(
                tool_calls=[{"id": f"a{i}", "function": {"name": "answer-user", "arguments": {"text": text}}}]
            ),
            state=w_ans,
            tools=tools,
        )
        assert dec.kind == "wait" and dec.wait_kind == "prompt"
        assert dec.delivered_reply is not None and dec.delivered_reply.text == text
        assert w_ans.closed_reason is None
    dec_rej3 = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "r3", "function": {"name": "reject", "arguments": {"text": "Отказ 3"}}}]
        ),
        state=w_ans,
        tools=tools,
    )
    assert dec_rej3.kind == "close"
    assert dec_rej3.close_reason == "answer_limit"
    assert dec_rej3.executed is True
    assert dec_rej3.delivered_reply is not None and dec_rej3.delivered_reply.text == "Отказ 3"
    assert w_ans.quotas.delivered_final_replies == 3
    assert w_ans.quotas.final_reply_remaining == 0

    # 13d. 1 invalid answer-user + 2 valid deliveries -> NOT answer_limit! Next valid -> normal quota refusal!
    w_sep = WorkGraphState.start(
        thread_id="r13-sep",
        prompt="Проверка раздельных счётчиков",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    d_inv = dispatch_turn(
        _ollama_reply(tool_calls=[{"id": "inv1", "function": {"name": "answer-user", "arguments": {}}}]),
        state=w_sep,
        tools=tools,
    )
    assert d_inv.kind == "retry"
    assert w_sep.quotas.final_reply_remaining == 2
    assert w_sep.quotas.delivered_final_replies == 0

    d_ok1 = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "ok1", "function": {"name": "answer-user", "arguments": {"text": "Выдача 1"}}}]
        ),
        state=w_sep,
        tools=tools,
    )
    assert d_ok1.kind == "wait" and w_sep.quotas.final_reply_remaining == 1
    assert w_sep.quotas.delivered_final_replies == 1

    d_ok2 = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "ok2", "function": {"name": "reject", "arguments": {"text": "Выдача 2"}}}]
        ),
        state=w_sep,
        tools=tools,
    )
    assert d_ok2.kind == "wait"  # NOT answer_limit because only 2 delivered!
    assert w_sep.closed_reason is None
    assert w_sep.quotas.final_reply_remaining == 0
    assert w_sep.quotas.delivered_final_replies == 2

    d_over = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "over", "function": {"name": "answer-user", "arguments": {"text": "Выдача 3?"}}}]
        ),
        state=w_sep,
        tools=tools,
    )
    assert d_over.kind == "retry"  # normal quota refusal, NOT answer_limit!
    assert d_over.executed is False
    assert w_sep.quotas.delivered_final_replies == 2
    assert w_sep.consecutive_failures.as_tuple() == (0, 1)

    # 13e. All orchestrator quotas == 0 -> available=[], valid answer-user -> quota refusal, valid ask-user -> question_limit
    w_zero = WorkGraphState.start(
        thread_id="r13-zero",
        prompt="Все квоты 0",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    w_zero.quotas.delegate_remaining = 0
    w_zero.quotas.ask_user_remaining = 0
    w_zero.quotas.final_reply_remaining = 0
    w_zero.quotas.delivered_final_replies = 2
    assert available_actions_for_state("orchestrator", tools, w_zero) == []

    d_zero_ans = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "z1", "function": {"name": "answer-user", "arguments": {"text": "Ответ"}}}]
        ),
        state=w_zero,
        tools=tools,
    )
    assert d_zero_ans.kind == "retry"
    assert d_zero_ans.available_actions == ()
    assert d_zero_ans.diagnostic is not None
    assert "Доступные действия — []" in d_zero_ans.diagnostic
    assert "Исправление — учитывай, что все квоты действий исчерпаны." in d_zero_ans.diagnostic
    assert "Доступных для исполнения действий нет." in d_zero_ans.diagnostic

    # In the exact same zero-quota state, valid ask-user triggers question_limit!
    d_zero_ask = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "z2", "function": {"name": "ask-user", "arguments": {"question": "Уточнить?"}}}]
        ),
        state=w_zero,
        tools=tools,
    )
    assert d_zero_ask.kind == "close" and d_zero_ask.close_reason == "question_limit"


# ---------------------------------------------------------------------------
# Check Row 14: Inspector quotas (40+10->submit), Curator quotas (5 QA, 3rd card confirmable, remark->last_card, 1 invalid+2 shown)
# ---------------------------------------------------------------------------


def test_row14_inspector_and_curator_quotas_last_card_and_resume_no_double_deduct() -> None:
    """Row 14: inspector submit available at 0/0; curator 6th QA refused; 3rd card remark -> last_card; resume keeps quotas."""
    insp_tools = build_tools("inspector", handle_catalog=available)
    cur_tools_initial = build_tools("curator", curator_branch="initial")
    cur_tools_after3 = build_tools("curator", curator_branch="after_third_card_remark")

    # 14a. Inspector exhausted 40 reads & 10 questions -> submit still available & executable
    add_insp = AddGraphState.from_admitted_form(
        thread_id="r14-insp",
        form=make_onboarding_form(),
        checklist="Чек-лист",
    )
    add_insp.inspector_quotas.read_remaining = 0
    add_insp.inspector_quotas.ask_user_remaining = 0
    assert available_actions_for_state("inspector", insp_tools, add_insp) == ["submit"]

    dec_insp_read = dispatch_turn(
        _ollama_reply(tool_calls=[{"id": "ir41", "function": {"name": "insp.hardware", "arguments": {}}}]),
        state=add_insp,
        tools=insp_tools,
        executor=lambda _req: Observation(data=[], observed_at="2026-10-27T07:00:00Z"),
    )
    assert dec_insp_read.kind == "retry"
    assert dec_insp_read.available_actions == ("submit",)

    dec_submit = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "sub1",
                    "function": {
                        "name": "submit",
                        "arguments": {
                            "full-desc": "Ubuntu сервер с веб-порталом",
                            "tags": ["host", "web"],
                            "tags-full-desc": {"host": "Ubuntu 24.04", "web": "Nginx"},
                        },
                    },
                }
            ]
        ),
        state=add_insp,
        tools=insp_tools,
    )
    assert dec_submit.kind == "handoff"
    assert dec_submit.executed is True
    assert add_insp.active_role == "curator"
    assert add_insp.artifact is not None

    # 14b. Curator exhausted 5 QA -> 6th QA refused; 3rd card shown & confirmable before remark;
    # remark to 3rd shown card -> after_third_card_remark -> valid confirmation gives last_card before 4th show!
    add_insp.curator_quotas.qa_remaining = 0
    dec_qa6 = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "qa6", "function": {"name": "QA", "arguments": {"question": "Какая площадка?"}}}]
        ),
        state=add_insp,
        tools=cur_tools_initial,
    )
    assert dec_qa6.kind == "retry"
    assert dec_qa6.available_actions == ("confirmation", "deny")

    valid_card_args = {
        "short-desc": "Веб-сервер портала",
        "server-name": "web-01",
        "tags-short-desc": {"host": "Ubuntu 24.04", "web": "Nginx"},
    }
    # Show 3 cards, applying remarks to #1 and #2 (verifying resume does NOT re-deduct confirmation quota!)
    pending_card3 = None
    for rev in (1, 2, 3):
        dec_card = dispatch_turn(
            _ollama_reply(
                tool_calls=[{"id": f"card-{rev}", "function": {"name": "confirmation", "arguments": valid_card_args}}]
            ),
            state=add_insp,
            tools=cur_tools_initial,
        )
        assert dec_card.kind == "wait" and dec_card.wait_kind == "card"
        assert dec_card.card_revision == rev
        assert add_insp.curator_quotas.shown_cards == rev
        assert add_insp.curator_quotas.confirmation_remaining == 3 - rev
        assert add_insp.curator_branch == "initial"  # 3rd card STILL confirmable before remark!
        if rev < 3:
            assert dec_card.pending_wait_call is not None
            rem_before = add_insp.curator_quotas.confirmation_remaining
            apply_wait_resolution(
                add_insp,
                dec_card.pending_wait_call,
                text=f"Уточни название #{rev}",
                received_at="2026-10-27T07:05:00Z",
            )
            assert add_insp.curator_quotas.confirmation_remaining == rem_before  # zero secondary deduction!
            assert add_insp.curator_branch == "initial"
        else:
            pending_card3 = dec_card.pending_wait_call

    # Engineer sends remark to 3rd shown card -> enters after_third_card_remark
    assert pending_card3 is not None
    apply_wait_resolution(
        add_insp,
        pending_card3,
        text="Поменяй ещё раз название",
        received_at="2026-10-27T07:10:00Z",
    )
    assert add_insp.curator_branch == "after_third_card_remark"
    assert available_actions_for_state("curator", cur_tools_after3, add_insp) == ["confirmation", "deny"]

    # Valid confirmation after 3rd card remark -> last_card BEFORE 4th show!
    dec_last = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "card-4", "function": {"name": "confirmation", "arguments": valid_card_args}}]
        ),
        state=add_insp,
        tools=cur_tools_after3,
    )
    assert dec_last.kind == "close"
    assert dec_last.close_reason == "last_card"
    assert dec_last.format_valid is True and dec_last.executed is False
    assert add_insp.curator_quotas.shown_cards == 3  # NO 4th card shown!
    assert add_insp.closed_reason == "last_card"

    # 14c. 1 invalid confirmation + 2 shown cards -> NOT after_third_card_remark -> normal quota refusal, NOT last_card!
    add_2shown = AddGraphState.from_admitted_form(
        thread_id="r14-2shown",
        form=make_onboarding_form(),
        checklist="Чек-лист",
    )
    add_2shown.handoff_to_curator(add_insp.artifact)
    # 1 invalid confirmation (5 words in server-name)
    d_bad_conf = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "bad-c",
                    "function": {
                        "name": "confirmation",
                        "arguments": {
                            "short-desc": "Веб-сервер",
                            "server-name": "раз два три четыре пять",
                            "tags-short-desc": {"host": "Ubuntu", "web": "Nginx"},
                        },
                    },
                }
            ]
        ),
        state=add_2shown,
        tools=cur_tools_initial,
    )
    assert d_bad_conf.kind == "retry"
    assert add_2shown.curator_quotas.confirmation_remaining == 2
    assert add_2shown.curator_quotas.shown_cards == 0

    for rev in (1, 2):
        dc = dispatch_turn(
            _ollama_reply(
                tool_calls=[{"id": f"c2-{rev}", "function": {"name": "confirmation", "arguments": valid_card_args}}]
            ),
            state=add_2shown,
            tools=cur_tools_initial,
        )
        assert dc.kind == "wait" and dc.pending_wait_call is not None
        apply_wait_resolution(
            add_2shown,
            dc.pending_wait_call,
            text="Замечание",
            received_at="2026-10-27T07:15:00Z",
        )
    assert add_2shown.curator_quotas.shown_cards == 2
    assert add_2shown.curator_quotas.confirmation_remaining == 0
    assert add_2shown.curator_branch == "initial"  # NOT after_third_card_remark!

    # Next valid confirmation hits normal quota refusal, NOT last_card!
    d_norm = dispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "c2-3", "function": {"name": "confirmation", "arguments": valid_card_args}}]
        ),
        state=add_2shown,
        tools=cur_tools_initial,
    )
    assert d_norm.kind == "retry"
    assert d_norm.close_reason is None
    assert add_2shown.consecutive_failures.as_tuple() == (0, 1)


# ---------------------------------------------------------------------------
# Async adispatch_turn, CancelledError propagation, ceiling model_limit, deferred delegate resume
# ---------------------------------------------------------------------------


async def test_async_dispatch_cancellation_ceiling_and_deferred_delegate_resume() -> None:
    """Verify async executor support, CancelledError propagation, ceiling=model_limit, and apply_delegate_result."""
    local_tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    run = LocalAgentRunState.new_run(
        thread_id="async-1",
        run_id="run-async",
        parent_call_id="del-async",
        prompt="Замерь CPU сейчас",
        server_record=make_site_record(),
        server_tags=("host",),
    )

    async def async_ok(_req: ActionExecutionRequest) -> Observation:
        await asyncio.sleep(0)
        return Observation(data=[{"cpu_pct": 24}], observed_at="2026-10-27T07:00:00Z")

    dec = await adispatch_turn(
        _ollama_reply(
            tool_calls=[{"id": "a1", "function": {"name": "host.now_resources", "arguments": {}}}]
        ),
        state=run,
        tools=local_tools,
        executor=async_ok,
    )
    assert dec.kind == "continue" and dec.executed is True
    assert run.quotas.read_remaining == 19

    # CancelledError MUST propagate (Stop button cooperative cancellation), NOT become internal_error!
    async def async_cancelled(_req: ActionExecutionRequest) -> Observation:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await adispatch_turn(
            _ollama_reply(
                tool_calls=[{"id": "a2", "function": {"name": "host.now_resources", "arguments": {}}}]
            ),
            state=run,
            tools=local_tools,
            executor=async_cancelled,
        )

    # at_model_call_ceiling=True checks format, executes NOTHING, closes model_limit
    w_ceil = WorkGraphState.start(
        thread_id="ceil-1",
        prompt="CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    orch_tools = build_tools("orchestrator")
    sink = InMemoryDispatchEventSink()
    dec_ceil = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {"id": "ans100", "function": {"name": "answer-user", "arguments": {"text": "Готово"}}}
            ]
        ),
        state=w_ceil,
        tools=orch_tools,
        at_model_call_ceiling=True,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t100", model_call_id="mc-100"),
    )
    assert dec_ceil.kind == "close"
    assert dec_ceil.close_reason == "model_limit"
    assert dec_ceil.format_valid is True and dec_ceil.executed is False
    assert w_ceil.quotas.delivered_final_replies == 0
    assert sink.validation_for("mc-100") is not None
    assert sink.validation_for("mc-100").format_valid is True  # type: ignore[union-attr]
    assert sink.validation_for("mc-100").executed is False  # type: ignore[union-attr]

    # Deferred delegate (executor=None) + apply_delegate_result does NOT re-deduct delegate quota
    w_def = WorkGraphState.start(
        thread_id="def-del",
        prompt="CPU",
        received_at="2026-10-27T07:00:00Z",
        servers=[make_site_record()],
    )
    d_del = dispatch_turn(
        _ollama_reply(
            tool_calls=[
                {
                    "id": "d-def-1",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "NAME-SITE-A", "prompt": "CPU"},
                    },
                }
            ]
        ),
        state=w_def,
        tools=orch_tools,
        executor=None,
    )
    assert d_del.kind == "delegate"
    assert w_def.quotas.delegate_remaining == 14
    apply_delegate_result(w_def, d_del, result_content="CPU 24 %")
    assert w_def.quotas.delegate_remaining == 14  # zero secondary deduction!
    mi = assemble_orchestrator_input(w_def, instruction="ORCH")
    assert any(isinstance(m, ToolMessage) and m.tool_call_id == "d-def-1" for m in mi.messages)
    assert isinstance(w_def.history[-1], ExecutedActionEvent)
    assert HANDLES_BY_NAME["host.load_profile"].name == "host.load_profile"

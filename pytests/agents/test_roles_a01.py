"""Phase A-01 tests for A01: graph/role separation, preflight gate, state models, CardFields."""

from __future__ import annotations

import copy
from dataclasses import dataclass

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from stackhand.agents import (
    GRAPH_SPECS,
    HISTORY_BOUNDARIES,
    ROLE_ACTION_SPECS,
    ROLE_SPECS,
    WAIT_ALLOWED_INPUTS,
    AddGraphState,
    CardFields,
    ConsecutiveFailures,
    CuratorQuotas,
    DelegateArgs,
    FormNotAdmittedError,
    InspectorArtifact,
    InvalidRoleTransitionError,
    InvalidStateError,
    LocalAgentRunState,
    OrchestratorQuotas,
    WaitState,
    WorkGraphState,
    allowed_actions_for_role,
    allowed_inputs_for_wait,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_model_input,
    assemble_orchestrator_input,
    get_graph_spec,
    get_role_spec,
    is_valid_wait_target,
    normalize_working_handle_families,
    role_action_validators,
    role_history_boundary,
)

from .fixtures_h01 import (
    TEST_H01_CATALOG,
    TestHandleCatalog,
    make_exchange_record,
    make_onboarding_form,
    make_site_record,
)


def test_work_graph_read_only_and_orchestrator_tools_only() -> None:
    """Check Row 1 (part 1): work chat asking to install collector stays strictly read-only."""
    work_spec = get_graph_spec("work")
    assert work_spec.entry_step == "orchestrator"
    assert work_spec.entry_role == "orchestrator"
    assert work_spec.requires_preflight is False
    assert work_spec.reachable_roles == ("orchestrator", "local_agent")
    assert work_spec.model_call_limit == 100
    assert work_spec.can_install_toolkit is False
    assert work_spec.can_write_server is False
    assert "added" not in work_spec.reachable_close_reasons
    assert "install_failed" not in work_spec.reachable_close_reasons

    orch_spec = get_role_spec("orchestrator")
    assert orch_spec.graph == "work"
    assert orch_spec.role_actions == ("delegate", "ask-user", "answer-user", "reject")
    assert orch_spec.uses_handle_catalog is False
    assert orch_spec.handle_family is None
    assert orch_spec.can_install_toolkit is False
    assert orch_spec.can_write_server is False
    assert all(
        tr.next_step != "install_toolkit_then_save" and tr.returns_to_role not in {"inspector", "curator"}
        for tr in orch_spec.transitions
    )

    state = WorkGraphState.start(
        thread_id="work-install-request",
        prompt="Поставь сборщик Telegraf на сервер сайта",
        received_at="2026-12-09T10:00:00+03:00",
        servers=[make_site_record(), make_exchange_record()],
    )
    model_input = assemble_orchestrator_input(state, instruction="Инструкция оркестратора")
    tool_names = [tool["function"]["name"] for tool in model_input.tools]
    assert tool_names == ["delegate", "ask-user", "answer-user", "reject"]
    assert not any("." in name for name in tool_names)


def test_add_graph_requires_preflight_and_rejects_model_input_for_unadmitted_form() -> None:
    """Check Row 1 (part 2): add starts with preflight; rejected/pending form builds no ModelInput."""
    add_spec = get_graph_spec("add")
    assert add_spec.entry_step == "preflight"
    assert add_spec.entry_role == "inspector"
    assert add_spec.requires_preflight is True
    assert add_spec.reachable_roles == ("inspector", "curator")
    assert add_spec.model_call_limit == 400
    assert add_spec.can_install_toolkit is True
    assert add_spec.can_write_server is True

    catalog = TestHandleCatalog()
    rejected = AddGraphState.from_rejected_form(
        thread_id="add-rejected-1",
        reason="Учётка не имеет прав установки тулкита.",
    )
    assert rejected.preflight_status == "rejected"
    assert rejected.admitted_form is None
    with pytest.raises(FormNotAdmittedError):
        assemble_inspector_input(rejected, instruction="Инструкция инспектора", handle_catalog=catalog)
    with pytest.raises(FormNotAdmittedError):
        assemble_model_input(rejected, instruction="Инструкция инспектора", handle_catalog=catalog)
    with pytest.raises(FormNotAdmittedError):
        assemble_curator_input(rejected, instruction="Инструкция куратора")

    pending = AddGraphState(thread_id="add-pending-1", preflight_status="pending")
    with pytest.raises(FormNotAdmittedError):
        assemble_inspector_input(pending, instruction="Инструкция инспектора", handle_catalog=catalog)
    with pytest.raises(FormNotAdmittedError):
        assemble_model_input(pending, instruction="Инструкция инспектора", handle_catalog=catalog)


def test_role_table_completeness_for_u03_and_e03() -> None:
    """Invariant 1 & 2: A01 table explicitly covers all 4 roles, quotas, actions, and boundaries."""
    assert set(GRAPH_SPECS.keys()) == {"work", "add"}
    assert set(ROLE_SPECS.keys()) == {"orchestrator", "local_agent", "inspector", "curator"}
    assert set(HISTORY_BOUNDARIES.keys()) == {"orchestrator", "local_agent", "inspector", "curator"}

    # No model role ever directly installs toolkit or writes server record (code-only after confirm).
    for role, spec in ROLE_SPECS.items():
        assert spec.can_install_toolkit is False
        assert spec.can_write_server is False
        boundary = role_history_boundary(role)
        assert boundary.isolates_thinking is True
        assert boundary.excludes_other_roles is True
        assert boundary.excludes_closed_chats is True
        assert boundary.resets_on_new_chat is True

    assert role_history_boundary("local_agent").run_scoped is True
    assert role_history_boundary("local_agent").resets_on_new_delegation is True
    assert role_history_boundary("orchestrator").run_scoped is False
    assert role_history_boundary("orchestrator").scope == "session"
    assert role_history_boundary("inspector").scope == "inspection"
    assert role_history_boundary("curator").scope == "curation"

    # Quotas match graphs.md and context-assembly.md.
    assert ROLE_SPECS["orchestrator"].quota_for_key("delegate").limit == 15
    assert ROLE_SPECS["orchestrator"].quota_for_key("ask-user").limit == 7
    assert ROLE_SPECS["orchestrator"].quota_for_key("ask-user").exhaustion == "question_limit"
    assert ROLE_SPECS["orchestrator"].quota_for_key("answer-user+reject").limit == 3
    assert ROLE_SPECS["orchestrator"].quota_for_key("answer-user+reject").tracks_delivered_separately is True

    assert ROLE_SPECS["local_agent"].quota_for_key("read").limit == 20
    assert ROLE_SPECS["local_agent"].quota_for_key("read").applies_to_handles is True
    assert ROLE_SPECS["local_agent"].wait_kinds == ()

    assert ROLE_SPECS["inspector"].quota_for_key("read").limit == 40
    assert ROLE_SPECS["inspector"].quota_for_key("ask-user").limit == 10
    assert ROLE_SPECS["inspector"].wait_kinds == ("question",)

    assert ROLE_SPECS["curator"].quota_for_key("QA").limit == 5
    assert ROLE_SPECS["curator"].quota_for_key("confirmation").limit == 3
    assert ROLE_SPECS["curator"].quota_for_key("confirmation").tracks_delivered_separately is True
    assert ROLE_SPECS["curator"].wait_kinds == ("question", "card")

    assert allowed_actions_for_role("curator", curator_branch="initial") == (
        "QA",
        "confirmation",
        "deny",
    )
    assert allowed_actions_for_role("curator", curator_branch="after_third_card_remark") == (
        "confirmation",
        "deny",
    )

    with pytest.raises(InvalidRoleTransitionError):
        get_role_spec("unknown")  # type: ignore[arg-type]
    with pytest.raises(InvalidRoleTransitionError):
        get_graph_spec("unknown")  # type: ignore[arg-type]


def test_wait_allowed_inputs_and_targets() -> None:
    """U03 transition table maps open graph waits accurately to allowed user inputs."""
    assert WAIT_ALLOWED_INPUTS["prompt"] == ("prompt", "stop")
    assert WAIT_ALLOWED_INPUTS["question"] == ("reply", "stop")
    assert WAIT_ALLOWED_INPUTS["card"] == ("confirm", "decline", "remark", "stop")

    assert allowed_inputs_for_wait("prompt", can_stop=True) == ("prompt", "stop")
    assert allowed_inputs_for_wait("question", can_stop=True) == ("reply", "stop")
    assert allowed_inputs_for_wait("card", can_stop=True) == ("confirm", "decline", "remark", "stop")
    assert allowed_inputs_for_wait("card", can_stop=False) == ("confirm", "decline", "remark")
    assert allowed_inputs_for_wait(None, can_stop=True) == ("stop",)
    assert allowed_inputs_for_wait(None, can_stop=False) == ()

    assert is_valid_wait_target("work", "prompt", "orchestrator") is True
    assert is_valid_wait_target("work", "question", "orchestrator") is True
    assert is_valid_wait_target("add", "question", "inspector") is True
    assert is_valid_wait_target("add", "question", "curator") is True
    assert is_valid_wait_target("add", "card", "curator") is True

    # Negative combinations must be rejected.
    assert is_valid_wait_target("work", "card", "orchestrator") is False
    assert is_valid_wait_target("work", "question", "local_agent") is False
    assert is_valid_wait_target("add", "prompt", "inspector") is False
    assert is_valid_wait_target("add", "card", "inspector") is False
    assert is_valid_wait_target("add", "question", "orchestrator") is False

    # State construction itself rejects illegal wait targets.
    with pytest.raises(InvalidRoleTransitionError):
        WorkGraphState(
            thread_id="w-bad-wait",
            initial_prompt="test",
            initial_prompt_received_at="2026-12-09T10:00:00Z",
            wait=WaitState(wait_kind="card", wait_target_role="curator", wait_id="w1"),
        )


def test_work_and_add_state_completeness_and_ceilings() -> None:
    """Invariant 3: state tracks quotas, consecutive series, model call ceilings, wait, and add artifacts."""
    series = ConsecutiveFailures()
    assert series.as_tuple() == (0, 0)
    # Example from graphs.md / retry-loop.md: 2 invalid, 1 quota refusal, 1 invalid -> (1,0), (2,0), (0,1), (1,0)
    series = series.record_invalid()
    assert series.as_tuple() == (1, 0)
    series = series.record_invalid()
    assert series.as_tuple() == (2, 0)
    series = series.record_quota_refusal()
    assert series.as_tuple() == (0, 1)
    series = series.record_invalid()
    assert series.as_tuple() == (1, 0)
    series = series.reset()
    assert series.as_tuple() == (0, 0)

    work = WorkGraphState.start(
        thread_id="t-work-1",
        prompt="Где сайт?",
        received_at="2026-12-09T10:00:00+03:00",
        servers=[make_site_record()],
    )
    assert work.model_call_limit == 100
    assert work.session_model_calls == 0
    assert work.active_diagnostic is None
    assert work.wait is None

    add = AddGraphState.from_admitted_form(
        thread_id="t-add-1",
        form=make_onboarding_form(),
        checklist="1. insp.hardware",
        others=[make_site_record()],
    )
    assert add.model_call_limit == 400
    assert add.preflight_status == "admitted"
    assert add.admitted_form is not None
    assert add.admitted_form.to_wire_dict() == {
        "conn-ip": "192.0.2.33",
        "conn-user": "FORM-USER-C",
        "description": "FORM-DESC-C",
    }
    assert add.curator_branch == "initial"
    assert add.current_card is None

    add.handoff_to_curator(
        {
            "full-desc": "Сервер сайта меню кафе",
            "tags": ["host", "web"],
            "tags-full-desc": {"host": "Ubuntu 24.04", "web": "nginx меню кафе"},
        }
    )
    assert add.active_role == "curator"
    assert add.artifact is not None
    card = add.set_current_card(
        {
            "server-name": "Сайт кафе",
            "short-desc": "Меню и заказы кафе",
            "tags-short-desc": {"host": "Linux", "web": "Сайт меню"},
        }
    )
    assert add.current_card == card
    assert add.curator_fields == {
        "server-name": "Сайт кафе",
        "short-desc": "Меню и заказы кафе",
        "tags-short-desc": {"host": "Linux", "web": "Сайт меню"},
    }
    add.enter_after_third_card_remark()
    assert add.curator_branch == "after_third_card_remark"


def test_quota_attempts_tracked_separately_from_delivered_and_shown() -> None:
    """Invariant 3: attempt budgets are decoupled from delivered replies and shown card revisions."""
    orch_q = OrchestratorQuotas(final_reply_remaining=0, delivered_final_replies=2)
    assert orch_q.to_prompt_limits()["answer-user+reject"] == 0
    assert orch_q.delivered_final_replies == 2

    cur_q = CuratorQuotas(confirmation_remaining=0, shown_cards=2)
    assert cur_q.to_prompt_limits()["confirmation"] == 0
    assert cur_q.shown_cards == 2

    with pytest.raises(InvalidStateError):
        OrchestratorQuotas(delegate_remaining=-1)
    with pytest.raises(InvalidStateError):
        CuratorQuotas(shown_cards=-1)


def test_card_fields_validation_word_limits_tags_and_public_projection() -> None:
    """Invariant 3 & roles-context.md: CardFields validates 4 open fields, word limits, and tags."""
    artifact = InspectorArtifact(
        full_desc="Полное описание с /var/www/cafe",
        tags=("host", "web", "unsupported:db"),
        tags_full_desc={
            "host": "Ubuntu 24.04",
            "web": "nginx /var/www/cafe",
            "unsupported:db": "PostgreSQL 16",
        },
    )
    card = CardFields.from_confirmation_and_artifact(
        {
            "server-name": "Сайт кафе Тверская 18",  # 4 words (max)
            "short-desc": " ".join(["слово"] * 49),  # 49 words (max)
            "tags-short-desc": {
                "host": " ".join(["хост"] * 30),  # 30 words (max)
                "web": "Сайт меню",
                "unsupported:db": "Обнаружена PostgreSQL вне обслуживания",
            },
        },
        artifact,
    )
    assert card.tags == ("host", "web", "unsupported:db")
    assert set(card.to_wire_dict().keys()) == {"server-name", "short-desc", "tags", "tags-short-desc"}
    assert set(card.to_public_dict().keys()) == {"server_name", "short_desc", "tags", "tags_short_desc"}
    assert "/var/www/cafe" not in str(card.to_public_dict())

    # Exceeding word limits: 5 words in name, 50 in short-desc, 31 in tag short desc.
    with pytest.raises(InvalidStateError):
        CardFields(
            server_name="Раз Два Три Четыре Пять",
            short_desc="Ок",
            tags=("host",),
            tags_short_desc={"host": "Linux"},
        )
    with pytest.raises(InvalidStateError):
        CardFields(
            server_name="Сайт",
            short_desc=" ".join(["слово"] * 50),
            tags=("host",),
            tags_short_desc={"host": "Linux"},
        )
    with pytest.raises(InvalidStateError):
        CardFields(
            server_name="Сайт",
            short_desc="Ок",
            tags=("host",),
            tags_short_desc={"host": " ".join(["слово"] * 31)},
        )
    # Missing host tag, missing tag key, extra tag key.
    with pytest.raises(InvalidStateError):
        CardFields(
            server_name="Сайт",
            short_desc="Ок",
            tags=("web",),
            tags_short_desc={"web": "Сайт"},
        )
    with pytest.raises(InvalidStateError):
        CardFields.from_confirmation_and_artifact(
            {
                "server-name": "Сайт",
                "short-desc": "Ок",
                "tags-short-desc": {"host": "Linux"},  # missing web & unsupported:db
            },
            artifact,
        )


def test_role_action_schemas_and_strict_validation() -> None:
    """Verify native function schemas for all 4 roles enforce strict types and additionalProperties=false."""
    for actions in ROLE_ACTION_SPECS.values():
        for name, spec in actions.items():
            schema = spec.tool_schema()
            assert schema["type"] == "function"
            assert schema["function"]["name"] == name
            assert schema["function"]["description"]
            params = schema["function"]["parameters"]
            assert params["type"] == "object"
            assert params["additionalProperties"] is False
            assert params["required"]
            assert "description" not in params
            assert "<" not in str(params) and ">" not in str(params)

    orch_validators = role_action_validators("orchestrator")
    parsed = orch_validators["delegate"].model_validate(
        {"server-name": "web-01", "prompt": "Замерь CPU"}
    )
    assert isinstance(parsed, DelegateArgs)
    assert parsed.server_name == "web-01"
    with pytest.raises(ValidationError):
        orch_validators["delegate"].model_validate({"server-name": 7, "prompt": "Замерь CPU"})
    with pytest.raises(ValidationError):
        orch_validators["delegate"].model_validate(
            {"server-name": "web-01", "prompt": "Замерь CPU", "extra": 1}
        )

    local_validators = role_action_validators("local_agent")
    with pytest.raises(ValidationError):
        local_validators["escalate"].model_validate({"kind": "invalid_kind", "text": "x"})


def test_test_catalog_has_exact_36_h01_handles_and_tag_normalization() -> None:
    """Sanity check our H01 test fixture matches docs/canon/contracts/handles.md counts."""
    assert len(TEST_H01_CATALOG) == 36
    assert sum(1 for h in TEST_H01_CATALOG if h.kind == "A") == 14
    assert sum(1 for h in TEST_H01_CATALOG if h.kind == "B") == 10
    assert sum(1 for h in TEST_H01_CATALOG if h.kind == "inspection") == 12
    assert normalize_working_handle_families(["host", "unsupported:db", "unsupported:1c"]) == {"host"}
    assert normalize_working_handle_families(["host", "web/nginx"]) == {"host", "web"}
    assert normalize_working_handle_families(["host", "web/apache", "docker"]) == {
        "host",
        "web",
        "docker",
    }


def test_graph_states_are_deepcopy_and_langgraph_checkpointer_safe() -> None:
    """Verify WorkGraphState, LocalAgentRunState, and AddGraphState round-trip through InMemorySaver."""
    work = WorkGraphState.start(
        thread_id="lg-work-1",
        prompt="Проверка состояния",
        received_at="2026-12-09T12:00:00Z",
        servers=[make_site_record()],
    )
    run = LocalAgentRunState.new_run(
        thread_id="lg-work-1",
        run_id="run-1",
        parent_call_id="call-1",
        prompt="Замерь CPU",
        server_record=make_site_record(),
        server_tags=["host", "web"],
    )
    add = AddGraphState.from_admitted_form(
        thread_id="lg-add-1",
        form=make_onboarding_form(),
        checklist="checklist",
        others=[make_site_record()],
    )
    add.handoff_to_curator(
        {
            "full-desc": "Полное описание",
            "tags": ["host"],
            "tags-full-desc": {"host": "Linux"},
        }
    )
    add.set_current_card(
        {
            "server-name": "Сервер 1",
            "short-desc": "Тестовый сервер",
            "tags-short-desc": {"host": "Linux"},
        }
    )

    assert copy.deepcopy(work).thread_id == "lg-work-1"
    assert copy.deepcopy(run).run_id == "run-1"
    assert copy.deepcopy(add).current_card == add.current_card

    @dataclass
    class WrapperState:
        work: WorkGraphState
        add: AddGraphState

    g = StateGraph(WrapperState)
    g.add_node("passthrough", lambda s: {"work": s.work, "add": s.add})
    g.add_edge(START, "passthrough")
    g.add_edge("passthrough", END)
    compiled = g.compile(checkpointer=InMemorySaver())
    out = compiled.invoke(
        WrapperState(work=work, add=add),
        {"configurable": {"thread_id": "lg-check"}},
    )
    assert out["work"].thread_id == "lg-work-1"
    assert out["add"].current_card.server_name == "Сервер 1"

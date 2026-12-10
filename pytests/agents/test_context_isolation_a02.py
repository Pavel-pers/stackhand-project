"""Phase A-01 tests for A02: six isolation examples, Check Rows 2/3/5/6, and secret/scope guards."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from stackhand.agents import (
    CURATOR_AFTER_THIRD_CARD_NOTE,
    AddGraphState,
    ContextAssemblyError,
    ExecutedActionEvent,
    LocalAgentRunState,
    ModelInput,
    WaitResolutionEvent,
    WorkGraphState,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    project_curator_other,
    project_inspector_form,
    project_local_agent_server,
    project_orchestrator_server,
)

from .fixtures_h01 import (
    RaiseloadServerRecord,
    TestHandleCatalog,
    TestHandleSpec,
    available_test_handles,
    make_exchange_record,
    make_onboarding_form,
    make_site_record,
)


def _wire_dump(model_input: ModelInput) -> str:
    """Serialize ModelInput messages + tools into one searchable JSON blob for canary auditing."""
    serialized_messages: list[dict[str, Any]] = []
    for msg in model_input.messages:
        entry: dict[str, Any] = {
            "type": msg.type,
            "content": msg.content,
            "additional_kwargs": msg.additional_kwargs,
        }
        if isinstance(msg, AIMessage):
            entry["tool_calls"] = msg.tool_calls
            entry["invalid_tool_calls"] = msg.invalid_tool_calls
        elif isinstance(msg, ToolMessage):
            entry["name"] = msg.name
            entry["tool_call_id"] = msg.tool_call_id
        serialized_messages.append(entry)
    return json.dumps(
        {"messages": serialized_messages, "tools": list(model_input.tools)},
        ensure_ascii=False,
    )


def _assert_markers(wire: str, *, must_have: set[str], must_exclude: set[str]) -> None:
    missing = {m for m in must_have if m not in wire}
    leaked = {m for m in must_exclude if m in wire}
    assert not missing, f"Missing expected markers: {sorted(missing)}"
    assert not leaked, f"Leaked forbidden markers: {sorted(leaked)}"


def test_six_isolation_examples_check_rows_2_3_5_6() -> None:
    """Verify all 6 isolation examples from roles-context.md (W2, B1, A1, A2, inspector, curator)."""
    site = make_site_record()
    exchange = make_exchange_record()
    form = make_onboarding_form()
    catalog = TestHandleCatalog()

    # Closed chat W1 (must NEVER leak into W2, local runs, inspector, or curator).
    closed_w1 = WorkGraphState.start(
        thread_id="chat-W1",
        prompt="OLD-CHAT-W1-QUESTION",
        received_at="2026-12-08T09:00:00Z",
        servers=[site, exchange],
    )
    closed_w1.record_executed_action(
        ExecutedActionEvent(
            call_id="w1-call-1",
            name="delegate",
            arguments={"server-name": "NAME-SITE-A", "prompt": "OLD-W1-TASK"},
            result_content="OLD-W1-DELEGATE-RESULT",
            thinking="OLD-W1-THINKING",
        )
    )
    closed_w1.closed_reason = "answer_limit"

    # --- 1) W2: New work chat orchestrator (Check Row 2) ---
    w2 = WorkGraphState.start(
        thread_id="chat-W2",
        prompt="NEW-W2-QUESTION",
        received_at="2026-12-09T10:00:00+03:00",
        servers=[site, exchange],
    )
    w2.record_executed_action(
        ExecutedActionEvent(
            call_id="w2-del-B1",
            name="delegate",
            arguments={"server-name": "NAME-EXCHANGE-B", "prompt": "TASK-B1"},
            result_content="DELEGATE-OUTCOME-B1",
            thinking="ORCH-W2-THINKING",
        )
    )
    w2_input = assemble_orchestrator_input(w2, instruction="ORCH-STATIC-INSTR")

    # --- 2) B1: Local agent run on exchange (`host`, `docker`) (Check Row 3) ---
    b1 = LocalAgentRunState.new_run(
        thread_id="chat-W2",
        run_id="run-B1",
        parent_call_id="w2-del-B1",
        prompt="TASK-B1",
        server_record=exchange,
        server_tags=exchange["tags"],
        server_id="srv-exchange",
    )
    b1.record_executed_action(
        ExecutedActionEvent(
            call_id="b1-read-1",
            name="docker.now_containers",
            arguments={},
            result_content='{"data":[{"container":"LOCAL-RAW-B1"}],"observed_at":"2026-12-09T10:01:00Z","warnings":[],"truncated":false}',
            thinking="LOCAL-THINKING-B1",
        )
    )
    b1_input = assemble_local_agent_input(
        b1, instruction="LOCAL-STATIC-INSTR", handle_catalog=catalog
    )

    # --- 3) A1: Local agent 1st run on site (`host`, `web`) (Check Row 3) ---
    a1 = LocalAgentRunState.new_run(
        thread_id="chat-W2",
        run_id="run-A1",
        parent_call_id="w2-del-A1",
        prompt="TASK-A1-FIRST",
        server_record=site,
        server_tags=site["tags"],
        server_id="srv-site",
    )
    a1.record_executed_action(
        ExecutedActionEvent(
            call_id="a1-read-1",
            name="web.now_probe",
            arguments={},
            result_content='{"data":[{"probe":"LOCAL-RAW-A1"}],"observed_at":"2026-12-09T10:02:00Z","warnings":[],"truncated":false}',
            thinking="LOCAL-THINKING-A1",
        )
    )
    a1_input = assemble_local_agent_input(
        a1, instruction="LOCAL-STATIC-INSTR", handle_catalog=catalog
    )

    # --- 4) A2: Local agent 2nd run on site (`host`, `web`) (Check Row 3) ---
    a2 = LocalAgentRunState.new_run(
        thread_id="chat-W2",
        run_id="run-A2",
        parent_call_id="w2-del-A2",
        prompt="TASK-A2-SECOND",
        server_record=site,
        server_tags=site["tags"],
        server_id="srv-site",
    )
    assert a2.run_id != a1.run_id
    assert a2.parent_call_id == "w2-del-A2"
    assert a2.history == []
    assert a2.quotas.read_remaining == 20
    a2_input = assemble_local_agent_input(
        a2, instruction="LOCAL-STATIC-INSTR", handle_catalog=catalog
    )

    # --- 5) Inspector on admitted form with SSH key canary (Check Row 5) ---
    add_state = AddGraphState.from_admitted_form(
        thread_id="add-C1",
        form=form,
        checklist="CHECKLIST-INSPECTOR-C",
        others=[site, exchange],
    )
    add_state.record_inspector_executed(
        ExecutedActionEvent(
            call_id="insp-1",
            name="insp.hardware",
            arguments={},
            result_content='{"data":[{"cpu":"INSPECTOR-RAW-OBS-C"}],"observed_at":"2026-12-09T11:00:00Z","warnings":[],"truncated":false}',
            thinking="INSPECTOR-THINKING-C",
        )
    )
    add_state.record_inspector_executed(
        WaitResolutionEvent(
            call_id="insp-ask-1",
            action_name="ask-user",
            action_arguments={"question": "INSPECTOR-QUESTION-C"},
            input_kind="reply",
            text="INSPECTOR-REPLY-C",
            received_at="2026-12-09T11:01:00Z",
            thinking="INSPECTOR-ASK-THINKING-C",
        )
    )
    insp_input = assemble_inspector_input(
        add_state, instruction="INSPECTOR-STATIC-INSTR", handle_catalog=catalog
    )

    # --- 6) Curator after accepted submit artifact (Check Row 6) ---
    add_state.handoff_to_curator(
        {
            "full-desc": "SUBMIT-ARTIFACT-FACT-C",
            "tags": ["host", "unsupported:db"],
            "tags-full-desc": {
                "host": "SUBMIT-TAG-HOST-C",
                "unsupported:db": "SUBMIT-TAG-DB-C",
            },
        }
    )
    add_state.record_curator_resolution(
        WaitResolutionEvent(
            call_id="cur-qa-1",
            action_name="QA",
            action_arguments={"question": "CURATOR-QA-QUESTION-C"},
            input_kind="reply",
            text="CURATOR-QA-REPLY-C",
            received_at="2026-12-09T11:05:00Z",
            thinking="CURATOR-THINKING-C",
        )
    )
    cur_input = assemble_curator_input(add_state, instruction="CURATOR-STATIC-INSTR")

    # Universal secrets & closed-chat markers forbidden across ALL 6 ModelInputs.
    universal_forbidden = {
        "SSH-KEY-SITE-A-SECRET",
        "SSH-KEY-EXCHANGE-B-SECRET",
        "SSH-KEY-FORM-C-SECRET",
        "DATE-SITE-A",
        "DATE-EXCHANGE-B",
        "OLD-CHAT-W1-QUESTION",
        "OLD-W1-TASK",
        "OLD-W1-DELEGATE-RESULT",
        "OLD-W1-THINKING",
    }

    # Verify 1: Orchestrator W2 (Check Row 2)
    w2_wire = _wire_dump(w2_input)
    _assert_markers(
        w2_wire,
        must_have={
            "NAME-SITE-A",
            "SHORT-SITE-A",
            "TAG-SHORT-HOST-A",
            "TAG-SHORT-WEB-A",
            "192.0.2.11",
            "USER-SITE-A",
            "NAME-EXCHANGE-B",
            "SHORT-EXCHANGE-B",
            "TAG-SHORT-HOST-B",
            "TAG-SHORT-DOCKER-B",
            "192.0.2.12",
            "USER-EXCHANGE-B",
            "NEW-W2-QUESTION",
            "ORCH-W2-THINKING",
            "DELEGATE-OUTCOME-B1",
        },
        must_exclude=universal_forbidden
        | {
            "FULL-SITE-A",
            "TAG-FULL-HOST-A",
            "TAG-FULL-WEB-A",
            "FULL-EXCHANGE-B",
            "TAG-FULL-HOST-B",
            "TAG-FULL-DOCKER-B",
            "LOCAL-RAW-B1",
            "LOCAL-THINKING-B1",
            "LOCAL-RAW-A1",
            "LOCAL-THINKING-A1",
            "INSPECTOR-RAW-OBS-C",
            "INSPECTOR-THINKING-C",
            "SUBMIT-ARTIFACT-FACT-C",
            "CURATOR-THINKING-C",
        },
    )
    assert [t["function"]["name"] for t in w2_input.tools] == [
        "delegate",
        "ask-user",
        "answer-user",
        "reject",
    ]
    # Verify exact 6 keys per server in orchestrator JSON payload.
    assert isinstance(w2_input.messages[1].content, str)
    w2_task_json = json.loads(w2_input.messages[1].content.split("\n", 1)[1])
    assert len(w2_task_json["servers"]) == 2
    for server_obj in w2_task_json["servers"]:
        assert set(server_obj.keys()) == {
            "server-name",
            "ip",
            "user",
            "tags",
            "short-desc",
            "tags-short-desc",
        }

    # Verify 2: Local agent B1 (exchange: host + docker -> 19 read handles + answer + escalate)
    b1_wire = _wire_dump(b1_input)
    _assert_markers(
        b1_wire,
        must_have={
            "FULL-EXCHANGE-B",
            "TAG-FULL-HOST-B",
            "TAG-FULL-DOCKER-B",
            "TASK-B1",
            "LOCAL-RAW-B1",
            "LOCAL-THINKING-B1",
        },
        must_exclude=universal_forbidden
        | {
            "NAME-EXCHANGE-B",
            "SHORT-EXCHANGE-B",
            "TAG-SHORT-HOST-B",
            "192.0.2.12",
            "USER-EXCHANGE-B",
            "FULL-SITE-A",
            "TAG-FULL-WEB-A",
            "TASK-A1-FIRST",
            "LOCAL-RAW-A1",
            "LOCAL-THINKING-A1",
            "ORCH-W2-THINKING",
            "NEW-W2-QUESTION",
        },
    )
    b1_tool_names = [t["function"]["name"] for t in b1_input.tools]
    b1_reads = [n for n in b1_tool_names if "." in n]
    assert len(b1_reads) == 19
    assert b1_tool_names[-2:] == ["answer", "escalate"]
    assert not any(n.startswith(("web.", "insp.")) for n in b1_reads)

    # Verify 3: Local agent A1 (site run 1: host + web -> 20 read handles + answer + escalate)
    a1_wire = _wire_dump(a1_input)
    _assert_markers(
        a1_wire,
        must_have={
            "FULL-SITE-A",
            "TAG-FULL-HOST-A",
            "TAG-FULL-WEB-A",
            "TASK-A1-FIRST",
            "LOCAL-RAW-A1",
            "LOCAL-THINKING-A1",
        },
        must_exclude=universal_forbidden
        | {
            "FULL-EXCHANGE-B",
            "TAG-FULL-DOCKER-B",
            "TASK-B1",
            "LOCAL-RAW-B1",
            "LOCAL-THINKING-B1",
            "TASK-A2-SECOND",
            "ORCH-W2-THINKING",
        },
    )
    a1_tool_names = [t["function"]["name"] for t in a1_input.tools]
    a1_reads = [n for n in a1_tool_names if "." in n]
    assert len(a1_reads) == 20
    assert a1_tool_names[-2:] == ["answer", "escalate"]
    assert not any(n.startswith(("docker.", "insp.")) for n in a1_reads)

    # Verify 4: Local agent A2 (site run 2: empty history, fresh quota, no A1 leakage!)
    a2_wire = _wire_dump(a2_input)
    _assert_markers(
        a2_wire,
        must_have={"FULL-SITE-A", "TAG-FULL-HOST-A", "TAG-FULL-WEB-A", "TASK-A2-SECOND"},
        must_exclude=universal_forbidden
        | {
            "TASK-A1-FIRST",
            "LOCAL-RAW-A1",
            "LOCAL-THINKING-A1",
            "TASK-B1",
            "LOCAL-RAW-B1",
            "LOCAL-THINKING-B1",
            "FULL-EXCHANGE-B",
            "ORCH-W2-THINKING",
        },
    )
    assert len(a2_input.messages) == 2  # Only SystemMessage + Task HumanMessage (empty history!)
    assert isinstance(a2_input.messages[0], SystemMessage)
    assert isinstance(a2_input.messages[1], HumanMessage)
    assert 'Осталось попыток — {"read":20}' in a2_input.messages[0].content
    assert [t["function"]["name"] for t in a2_input.tools] == a1_tool_names

    # Verify 5: Inspector (Check Row 5)
    insp_wire = _wire_dump(insp_input)
    _assert_markers(
        insp_wire,
        must_have={
            "192.0.2.33",
            "FORM-USER-C",
            "FORM-DESC-C",
            "CHECKLIST-INSPECTOR-C",
            "INSPECTOR-RAW-OBS-C",
            "INSPECTOR-THINKING-C",
            "INSPECTOR-QUESTION-C",
            "INSPECTOR-REPLY-C",
            "INSPECTOR-ASK-THINKING-C",
        },
        must_exclude=universal_forbidden
        | {
            "NAME-SITE-A",
            "SHORT-SITE-A",
            "FULL-SITE-A",
            "NAME-EXCHANGE-B",
            "SHORT-EXCHANGE-B",
            "FULL-EXCHANGE-B",
            "CURATOR-QA-QUESTION-C",
            "CURATOR-THINKING-C",
        },
    )
    insp_tool_names = [t["function"]["name"] for t in insp_input.tools]
    insp_reads = [n for n in insp_tool_names if n.startswith("insp.")]
    assert len(insp_reads) == 12
    assert insp_tool_names[-2:] == ["ask-user", "submit"]
    assert len(insp_tool_names) == 14
    assert not any(n.startswith(("host.", "web.", "docker.")) for n in insp_tool_names)

    # Verify 6: Curator with neighbors (Check Row 6)
    cur_wire = _wire_dump(cur_input)
    _assert_markers(
        cur_wire,
        must_have={
            "SUBMIT-ARTIFACT-FACT-C",
            "SUBMIT-TAG-HOST-C",
            "SUBMIT-TAG-DB-C",
            "unsupported:db",
            "NAME-SITE-A",
            "SHORT-SITE-A",
            "NAME-EXCHANGE-B",
            "SHORT-EXCHANGE-B",
            "CURATOR-QA-QUESTION-C",
            "CURATOR-QA-REPLY-C",
            "CURATOR-THINKING-C",
        },
        must_exclude=universal_forbidden
        | {
            "192.0.2.33",
            "FORM-USER-C",
            "FORM-DESC-C",
            "CHECKLIST-INSPECTOR-C",
            "INSPECTOR-RAW-OBS-C",
            "INSPECTOR-THINKING-C",
            "INSPECTOR-QUESTION-C",
            "INSPECTOR-REPLY-C",
            "INSPECTOR-ASK-THINKING-C",
            "FULL-SITE-A",
            "TAG-FULL-WEB-A",
            "TAG-SHORT-WEB-A",
            "192.0.2.11",
            "USER-SITE-A",
            "FULL-EXCHANGE-B",
            "TAG-FULL-DOCKER-B",
            "TAG-SHORT-DOCKER-B",
            "192.0.2.12",
            "USER-EXCHANGE-B",
        },
    )
    assert [t["function"]["name"] for t in cur_input.tools] == ["QA", "confirmation", "deny"]
    assert isinstance(cur_input.messages[1].content, str)
    cur_task_json = json.loads(cur_input.messages[1].content.split("\n", 1)[1])
    assert set(cur_task_json.keys()) == {"artifact", "others"}
    assert set(cur_task_json["artifact"].keys()) == {"full-desc", "tags", "tags-full-desc"}
    assert len(cur_task_json["others"]) == 2
    for neighbor in cur_task_json["others"]:
        assert set(neighbor.keys()) == {"server-name", "tags", "short-desc"}


def test_curator_without_neighbors_and_after_third_card_remark() -> None:
    """Check Row 6: curator works with empty `others=[]` and narrows tools after 3rd card remark."""
    add = AddGraphState.from_admitted_form(
        thread_id="add-first-server",
        form=make_onboarding_form(),
        checklist="checklist",
        others=(),
    )
    add.handoff_to_curator(
        {
            "full-desc": "Первый сервер компании",
            "tags": ["host"],
            "tags-full-desc": {"host": "Ubuntu 24.04"},
        }
    )
    initial_input = assemble_curator_input(add, instruction="CURATOR-INSTR")
    assert isinstance(initial_input.messages[1].content, str)
    task_json = json.loads(initial_input.messages[1].content.split("\n", 1)[1])
    assert task_json["others"] == []
    assert [t["function"]["name"] for t in initial_input.tools] == ["QA", "confirmation", "deny"]
    assert CURATOR_AFTER_THIRD_CARD_NOTE not in initial_input.messages[0].content

    # Transition to after_third_card_remark branch.
    add.curator_quotas.confirmation_remaining = 0
    add.curator_quotas.shown_cards = 3
    add.enter_after_third_card_remark()
    branch_input = assemble_curator_input(add, instruction="CURATOR-INSTR")
    assert [t["function"]["name"] for t in branch_input.tools] == ["confirmation", "deny"]
    assert (
        'Осталось попыток — {"QA":5,"confirmation":0}\n'
        "Доступны deny и confirmation. Новая карточка не показывается."
    ) in branch_input.messages[0].content


@pytest.mark.parametrize(
    ("tags", "expected_handle_count"),
    [
        (["host"], 15),
        (["host", "docker"], 19),
        (["host", "web"], 20),
        (["host", "web/nginx"], 20),
        (["host", "web/apache"], 20),
        (["host", "web", "docker"], 24),
        (["host", "unsupported:db", "unsupported:1c"], 15),
        (["host", "web", "unsupported:db", "unknown:custom"], 20),
    ],
)
def test_local_agent_handle_counts_for_all_tag_combinations_and_unsupported(
    tags: list[str],
    expected_handle_count: int,
) -> None:
    """Check Row 3 & H01: handle counts match 15 / 19 / 20 / 24 and 0 for unsupported:*."""
    run = LocalAgentRunState.new_run(
        thread_id="work-tags",
        run_id="run-tags",
        parent_call_id="del-tags",
        prompt="Проверь состояние",
        server_record={"full-desc": "Полное описание", "tags-full-desc": {"host": "Linux"}},
        server_tags=tags,
    )
    # Test BOTH HandleCatalogProtocol and callable H01 catalog interfaces.
    for catalog in (TestHandleCatalog(), available_test_handles):
        model_input = assemble_local_agent_input(
            run, instruction="LOCAL-INSTR", handle_catalog=catalog
        )
        names = [t["function"]["name"] for t in model_input.tools]
        read_handles = [n for n in names if "." in n]
        assert len(read_handles) == expected_handle_count
        assert names[-2:] == ["answer", "escalate"]


def test_legacy_local_role_callable_catalog_compatibility() -> None:
    """Ensure H01 callables accepting legacy 'local' role key also work seamlessly."""

    def legacy_h01_available(role: str, tags: Sequence[str] = ()) -> Mapping[str, TestHandleSpec]:
        if role != "local":
            return {}
        return available_test_handles("local_agent", tags)

    run = LocalAgentRunState.new_run(
        thread_id="work-legacy",
        run_id="run-legacy",
        parent_call_id="del-legacy",
        prompt="Проверь CPU",
        server_record={"full-desc": "Описание", "tags-full-desc": {"host": "Linux"}},
        server_tags=["host", "web"],
    )
    model_input = assemble_local_agent_input(
        run, instruction="LOCAL-INSTR", handle_catalog=legacy_h01_available
    )
    assert len([t for t in model_input.tools if "." in t["function"]["name"]]) == 20


def test_allowlist_strips_ssh_keys_and_respects_deferred_raiseload() -> None:
    """Invariant 4: allowlist projections never touch deferred ssh_key and strip extra keys."""
    orm_row = RaiseloadServerRecord(
        server_name="ORM-SITE",
        conn_ip="192.0.2.50",
        conn_user="ops",
        short_desc="Краткое описание",
        full_desc="Полное описание",
        tags=["host", "web"],
        tags_short_desc={"host": "Linux", "web": "nginx"},
        tags_full_desc={"host": "Ubuntu 24.04", "web": "nginx 1.24"},
    )
    # Confirm accessing ssh_key directly WOULD fail (proving our projections never read it).
    with pytest.raises(RuntimeError, match="deferred_raiseload"):
        _ = orm_row.ssh_key

    orch_proj = project_orchestrator_server(orm_row).to_wire_dict()
    assert set(orch_proj.keys()) == {
        "server-name",
        "ip",
        "user",
        "tags",
        "short-desc",
        "tags-short-desc",
    }

    local_proj = project_local_agent_server(orm_row).to_wire_dict()
    assert set(local_proj.keys()) == {"full-desc", "tags-full-desc"}

    curator_proj = project_curator_other(orm_row).to_wire_dict()
    assert set(curator_proj.keys()) == {"server-name", "tags", "short-desc"}

    raw_form = {
        "conn-ip": "192.0.2.55",
        "conn-user": "admin",
        "conn-ssh-key": "ULTRA-SECRET-PRIVATE-KEY",
        "description": "Новый сервер",
        "extra_secret": "SHOULD-BE-STRIPPED",
    }
    form_proj = project_inspector_form(raw_form).to_wire_dict()
    assert form_proj == {
        "conn-ip": "192.0.2.55",
        "conn-user": "admin",
        "description": "Новый сервер",
    }
    assert "ULTRA-SECRET-PRIVATE-KEY" not in json.dumps(form_proj)
    assert "SHOULD-BE-STRIPPED" not in json.dumps(form_proj)


def test_catalog_defense_in_depth_rejects_foreign_handle_families() -> None:
    """Invariant 4 & 5: assembler refuses foreign handle families injected by a misbehaving catalog."""
    leaked_docker = available_test_handles("local_agent", ["host", "docker"])[
        "docker.now_containers"
    ].tool_schema()
    leaked_insp = available_test_handles("inspector")["insp.hardware"].tool_schema()
    leaked_host = available_test_handles("local_agent", ["host"])[
        "host.now_resources"
    ].tool_schema()

    site_run = LocalAgentRunState.new_run(
        thread_id="w-guard",
        run_id="r-guard",
        parent_call_id="d-guard",
        prompt="Замерь CPU",
        server_record={"full-desc": "Сайт", "tags-full-desc": {"host": "Linux", "web": "nginx"}},
        server_tags=["host", "web"],
    )
    with pytest.raises(ContextAssemblyError, match="not permitted"):
        assemble_local_agent_input(
            site_run,
            instruction="LOCAL",
            handle_catalog=lambda _r, _t: [leaked_host, leaked_docker],
        )
    with pytest.raises(ContextAssemblyError, match="not permitted"):
        assemble_local_agent_input(
            site_run,
            instruction="LOCAL",
            handle_catalog=lambda _r, _t: [leaked_host, leaked_insp],
        )

    add = AddGraphState.from_admitted_form(
        thread_id="add-guard",
        form=make_onboarding_form(),
        checklist="checklist",
    )
    with pytest.raises(ContextAssemblyError, match="not permitted"):
        assemble_inspector_input(
            add,
            instruction="INSPECTOR",
            handle_catalog=lambda _r, _t: [leaked_insp, leaked_host],
        )


def test_message_types_strict_order_for_all_roles() -> None:
    """Sanity check position 1 is single SystemMessage and position 2 is task HumanMessage."""
    catalog = TestHandleCatalog()
    w = WorkGraphState.start(
        thread_id="t1",
        prompt="Вопрос",
        received_at="2026-12-09T10:00:00Z",
        servers=[make_site_record()],
    )
    r = LocalAgentRunState.new_run(
        thread_id="t1",
        run_id="r1",
        parent_call_id="c1",
        prompt="Задача",
        server_record=make_site_record(),
        server_tags=["host", "web"],
    )
    a = AddGraphState.from_admitted_form(
        thread_id="t2",
        form=make_onboarding_form(),
        checklist="checklist",
    )

    inputs: list[ModelInput] = [
        assemble_orchestrator_input(w, instruction="I-O"),
        assemble_local_agent_input(r, instruction="I-L", handle_catalog=catalog),
        assemble_inspector_input(a, instruction="I-I", handle_catalog=catalog),
    ]
    a.handoff_to_curator(
        {"full-desc": "f", "tags": ["host"], "tags-full-desc": {"host": "h"}}
    )
    inputs.append(assemble_curator_input(a, instruction="I-C"))

    for model_input in inputs:
        msgs: tuple[BaseMessage, ...] = tuple(model_input.messages)
        assert isinstance(msgs[0], SystemMessage)
        assert isinstance(msgs[1], HumanMessage)
        assert sum(1 for m in msgs if isinstance(m, SystemMessage)) == 1

"""Real integration tests with merged Group U (`stackhand.app`), Group H (`stackhand.handles`), and Group I (`stackhand.inference`).

Closes deferred check `DC-A01-02b`:
- Verifies A02 allowlist projections & `assemble_model_input` over real SQLite `ServerRepository`
  records AND raw SQLAlchemy `ServerRow` ORM objects with real `deferred_raiseload=True` on `ssh_key`.
- Verifies A03 `delegate` disambiguation directly against `ServerRepository.resolve_server_for_delegate`.
- Verifies A05 `JournalStoreDispatchSink` writing real U02 events (`tool.started`, `tool.rejected`,
  `tool.finished`, `system.error`), `ModelDispatchValidationRow`, `extract_replay_tool_record`, and
  secret redaction into SQLite `JournalStore`.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import InvalidRequestError
from sqlalchemy.orm import Session

from stackhand.agents import (
    ActionExecutionRequest,
    AddGraphState,
    InspectorArtifact,
    JournalStoreDispatchSink,
    LocalAgentRunState,
    TurnMetadata,
    WorkGraphState,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    build_tools,
    dispatch_turn,
    project_curator_others,
    project_local_agent_server,
    project_orchestrator_servers,
)
from stackhand.app import (
    JournalStore,
    ModelDispatchValidationRow,
    ServerFormInput,
    ServerRepository,
    ServerRow,
    create_schema,
    create_sqlite_engine,
)
from stackhand.handles import (
    Arguments,
    Observation,
    Window,
    available,
    validate_handle_arguments,
)
from stackhand.inference import ModelConfig, Reply, decode_ollama_reply, prepare_request

TEST_CONFIG = ModelConfig(model="stackhand-qwen38-27b:q8", seed=99)
SSH_KEY_1 = "-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY-KEY-PRIMARY-111\n-----END OPENSSH PRIVATE KEY-----"
SSH_KEY_2 = "-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY-KEY-STANDBY-222\n-----END OPENSSH PRIVATE KEY-----"
SSH_KEY_FORM = "-----BEGIN OPENSSH PRIVATE KEY-----\nCANARY-KEY-FORM-333\n-----END OPENSSH PRIVATE KEY-----"


def _seed_two_same_name_servers(repo: ServerRepository) -> tuple[str, str]:
    """Commit two servers with colliding server_name='web-prod' and distinct IPs/keys into SQLite."""
    intent1 = repo.create_install_intent(
        operation_id="op-web-1",
        session_id="add-sess-1",
        card_revision=1,
        manifest_version="v0.4-test",
        conn_ip="192.0.2.10",
        conn_user="ops-primary",
        ssh_key=SSH_KEY_1,
        server_name="web-prod",
        short_desc="Основной веб-сервер портала",
        full_desc="Полное описание основного веб-сервера на Ubuntu 24.04",
        tags=["host", "web"],
        tags_short_desc={"host": "Ubuntu 24.04 основной", "web": "Nginx портала"},
        tags_full_desc={"host": "Ubuntu 24.04 LTS, 8 vCPU", "web": "Nginx 1.24, сайт portal.local"},
        inspected_on=date(2026, 10, 27),
        server_id="srv-web-primary",
    )
    repo.commit_server_from_intent(intent1.operation_id, intent1.server_id, ready_verified=True)

    intent2 = repo.create_install_intent(
        operation_id="op-web-2",
        session_id="add-sess-2",
        card_revision=1,
        manifest_version="v0.4-test",
        conn_ip="192.0.2.20",
        conn_user="ops-standby",
        ssh_key=SSH_KEY_2,
        server_name="web-prod",
        short_desc="Резервный веб-сервер портала",
        full_desc="Полное описание резервного веб-сервера с Docker",
        tags=["host", "web", "docker"],
        tags_short_desc={
            "host": "Ubuntu 24.04 резерв",
            "web": "Nginx резервный",
            "docker": "Docker Engine",
        },
        tags_full_desc={
            "host": "Ubuntu 24.04 LTS, 4 vCPU",
            "web": "Nginx 1.24 standby",
            "docker": "Docker Engine 27, worker container",
        },
        inspected_on=date(2026, 10, 27),
        server_id="srv-web-standby",
    )
    repo.commit_server_from_intent(intent2.operation_id, intent2.server_id, ready_verified=True)
    return intent1.server_id, intent2.server_id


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
        elapsed_ns=20_000,
    )


# ---------------------------------------------------------------------------
# DC-A01-02b Closure: Real U01 ServerRepository + SQLAlchemy deferred_raiseload + A02 + A03
# ---------------------------------------------------------------------------


def test_dc_a01_02b_real_u01_server_repository_and_raiseload_safety(tmp_path: Path) -> None:
    """DC-A01-02b: A02 projections & delegate resolution work over real SQLite ServerRepository & ServerRow."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'servers.db'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    sid1, sid2 = _seed_two_same_name_servers(repo)

    # 1. Orchestrator projection via ServerRepository -> A02 assemble -> I-1 prepare_request
    orch_rows = repo.list_orchestrator_projections()
    assert len(orch_rows) == 2
    work_state = WorkGraphState.start(
        thread_id="u01-work-1",
        prompt="Проверь CPU на резервном web-prod",
        received_at="2026-10-27T07:00:00Z",
        servers=orch_rows,
    )
    orch_input = assemble_orchestrator_input(work_state, instruction="ORCH-INST")
    orch_wire = prepare_request(orch_input, TEST_CONFIG).body.decode("utf-8")
    assert "192.0.2.10" in orch_wire and "192.0.2.20" in orch_wire
    assert "CANARY-KEY" not in orch_wire
    assert "Полное описание" not in orch_wire

    # 2. A03 delegate resolution directly via real ServerRepository.resolve_server_for_delegate
    orch_tools = build_tools("orchestrator")
    resolved_targets: list[Any] = []

    def delegate_handler(req: ActionExecutionRequest) -> str:
        resolved_targets.append(req.delegate_target)
        return "CPU 19 %"

    # Missing IP for colliding name -> rejected BEFORE handler, 0 handler calls
    dec_bad = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "d-ambig",
                    "function": {
                        "name": "delegate",
                        "arguments": {"server-name": "web-prod", "prompt": "Проверь CPU"},
                    },
                }
            ]
        ),
        state=work_state,
        tools=orch_tools,
        executor=delegate_handler,
        server_resolver=repo,
    )
    assert dec_bad.kind == "retry"
    assert dec_bad.problem is not None and dec_bad.problem.path == "prompt"
    assert resolved_targets == []

    # Exact canonical IP of 2nd SQLite row -> resolves srv-web-standby!
    dec_ok = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "d-standby",
                    "function": {
                        "name": "delegate",
                        "arguments": {
                            "server-name": "web-prod",
                            "prompt": "IP 192.0.2.20\nПроверь CPU и контейнеры",
                        },
                    },
                }
            ]
        ),
        state=work_state,
        tools=orch_tools,
        executor=delegate_handler,
        server_resolver=repo,
    )
    assert dec_ok.kind == "continue" and dec_ok.executed is True
    assert dec_ok.delegate_target is not None
    assert dec_ok.delegate_target.server_id == sid2
    assert dec_ok.delegate_target.ip == "192.0.2.20"
    assert dec_ok.delegate_target.tags == ("host", "web", "docker")
    assert dec_ok.delegate_target.delegation_prompt == "Проверь CPU и контейнеры"

    # 3. Local agent projection via ServerRepository.get_local_agent_projection(sid2)
    la_proj = repo.get_local_agent_projection(sid2)
    run = LocalAgentRunState.new_run(
        thread_id="u01-work-1",
        run_id="run-u01-1",
        parent_call_id="d-standby",
        prompt=dec_ok.delegate_target.delegation_prompt,
        server_record=la_proj,
        server_tags=la_proj.tags,
        server_id=la_proj.server_id,
    )
    la_input = assemble_local_agent_input(run, instruction="LOCAL-INST", handle_catalog=available)
    la_wire = prepare_request(la_input, TEST_CONFIG).body.decode("utf-8")
    assert "Полное описание резервного веб-сервера с Docker" in la_wire
    assert "Полное описание основного веб-сервера" not in la_wire
    assert "CANARY-KEY" not in la_wire
    assert "ops-standby" not in la_wire
    assert len([t for t in la_input.tools if "." in t["function"]["name"]]) == 24  # host+web+docker

    # 4. Inspector & Curator projections via real ServerFormInput & ServerRepository
    form = ServerFormInput.model_validate(
        {
            "conn-ip": "192.0.2.30",
            "conn-user": "ops-new",
            "conn-ssh-key": SSH_KEY_FORM,
            "description": "Новый сервер аналитики",
        }
    )
    insp_proj = repo.build_inspector_projection(form)
    add_state = AddGraphState.from_admitted_form(
        thread_id="u01-add-1",
        form=insp_proj,
        checklist="Чек-лист осмотра",
    )
    insp_wire = prepare_request(
        assemble_inspector_input(add_state, instruction="INSP-INST", handle_catalog=available),
        TEST_CONFIG,
    ).body.decode("utf-8")
    assert "192.0.2.30" in insp_wire and "ops-new" in insp_wire
    assert "CANARY-KEY" not in insp_wire

    artifact = InspectorArtifact(
        full_desc="Сервер аналитики на Ubuntu",
        tags=("host",),
        tags_full_desc={"host": "Ubuntu 24.04"},
    )
    cur_proj = repo.build_curator_projection(artifact.to_wire_dict())
    add_state.handoff_to_curator(cur_proj["artifact"], others=cur_proj["others"])
    cur_wire = prepare_request(
        assemble_curator_input(add_state, instruction="CUR-INST"),
        TEST_CONFIG,
    ).body.decode("utf-8")
    assert "Основной веб-сервер портала" in cur_wire
    assert "Резервный веб-сервер портала" in cur_wire
    assert "CANARY-KEY" not in cur_wire
    assert "192.0.2.30" not in cur_wire

    # 5. Direct SQLAlchemy ORM ServerRow deferred_raiseload safety proof!
    with Session(engine) as session:
        orm_rows = list(session.scalars(select(ServerRow).order_by(ServerRow.server_id)).all())
        assert len(orm_rows) == 2
        # Confirm ssh_key truly has deferred_raiseload=True on the ORM row
        with pytest.raises(InvalidRequestError):
            _ = orm_rows[0].ssh_key
        # All Group A allowlist projections MUST succeed without touching ssh_key!
        proj_orch = project_orchestrator_servers(orm_rows)
        assert len(proj_orch) == 2
        proj_local = project_local_agent_server(orm_rows[0])
        assert proj_local.full_desc
        proj_cur = project_curator_others(orm_rows)
        assert len(proj_cur) == 2
        assert sid1 != sid2


# ---------------------------------------------------------------------------
# Real U02 SQLite JournalStore Integration via JournalStoreDispatchSink
# ---------------------------------------------------------------------------


def test_real_u02_journal_store_dispatch_events_replay_and_secret_redaction(tmp_path: Path) -> None:
    """A05 JournalStoreDispatchSink writes valid U02 events, ModelDispatchValidationRow, and replay records."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'journal.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sink = JournalStoreDispatchSink(store)

    session_id = "sess-u02-cpu"
    t0 = datetime(2026, 10, 27, 8, 0, 0, tzinfo=UTC)
    store.open_session(session_id, mode="work", ts=t0)

    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    work_sess = WorkGraphState.start(
        thread_id=session_id,
        prompt="Почасовой профиль CPU за 27 октября 2026 UTC",
        received_at=t0,
        servers=[],
    )
    run = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id="run-u02-1",
        parent_call_id="del-u02-1",
        prompt="Почасовой профиль CPU за 27 октября 2026 UTC",
        server_record={"full-desc": "Ubuntu host", "tags-full-desc": {"host": "Ubuntu 24.04"}},
        server_tags=("host",),
        server_id="srv-u02-1",
    )

    def real_h_executor(req: ActionExecutionRequest) -> Any:
        assert isinstance(req.parsed_model, Arguments)
        err = validate_handle_arguments(req.name, req.parsed_model)
        if err is not None:
            return err
        return Observation(
            data=[{"hour_utc": "00:00", "avg_pct": 19.5}],
            period=Window(start="2026-10-27T00:00:00Z", end="2026-10-28T00:00:00Z"),
            warnings=[],
            truncated=False,
        )

    # Record real model.started + model.finished for turn 1, then dispatch invalid start=[a] -> tool.rejected (1/0)
    la_model_input = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=available)
    la_prepared = prepare_request(la_model_input, TEST_CONFIG)
    store.record_model_started(
        session_id,
        role="local",
        turn_id="t1",
        model_call_id="mc-1",
        attempt_no=1,
        model_input={"messages_count": len(la_model_input.messages), "tools_count": len(la_model_input.tools)},
        sent_http_json=la_prepared.payload,
        run_id="run-u02-1",
        ts=t0,
    )
    store.record_model_finished(
        session_id,
        role="local",
        turn_id="t1",
        model_call_id="mc-1",
        attempt_no=1,
        status="ok",
        elapsed_ns=11_000,
        expected_tool=True,
        run_id="run-u02-1",
        ts=t0,
    )
    dec1 = dispatch_turn(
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
        state=run,
        session_state=work_sess,
        tools=tools,
        executor=real_h_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-1", ts=t0),
    )
    assert dec1.kind == "retry" and dec1.format_valid is False

    # Turn 2: swapped bounds -> tool.started + tool.finished(outcome="error", invalid-param)
    t2 = datetime(2026, 10, 27, 8, 0, 1, tzinfo=UTC)
    args2 = {
        "resource": "cpu",
        "window": {"start": "2026-10-28T00:00:00Z", "end": "2026-10-27T00:00:00Z"},
        "step": "hour",
    }
    dec2 = dispatch_turn(
        _ollama_reply([{"id": "r2", "function": {"name": "host.load_profile", "arguments": args2}}]),
        state=run,
        session_state=work_sess,
        tools=tools,
        executor=real_h_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t2", model_call_id="mc-2", ts=t2, is_fixture=True, fixture_ref="cpu-r2"),
    )
    assert dec2.kind == "continue" and dec2.executed is True

    # Turn 3: valid bounds -> tool.started + tool.finished(outcome="ok", Observation)
    t3 = datetime(2026, 10, 27, 8, 0, 2, tzinfo=UTC)
    args3 = {
        "resource": "cpu",
        "window": {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"},
        "step": "hour",
    }
    dec3 = dispatch_turn(
        _ollama_reply([{"id": "r3", "function": {"name": "host.load_profile", "arguments": args3}}]),
        state=run,
        session_state=work_sess,
        tools=tools,
        executor=real_h_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t3", model_call_id="mc-3", ts=t3, is_fixture=True, fixture_ref="cpu-r3"),
    )
    assert dec3.kind == "continue" and dec3.executed is True

    # Turn 4: adversarial model echoes ssh_key + PEM in extra rejected argument -> redacted, no SecretLeakageError!
    t4 = datetime(2026, 10, 27, 8, 0, 3, tzinfo=UTC)
    dec4 = dispatch_turn(
        _ollama_reply(
            [
                {
                    "id": "r4",
                    "function": {
                        "name": "host.now_resources",
                        "arguments": {"ssh_key": SSH_KEY_1, "note": SSH_KEY_2},
                    },
                }
            ]
        ),
        state=run,
        session_state=work_sess,
        tools=tools,
        executor=real_h_executor,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t4", model_call_id="mc-4", ts=t4),
    )
    assert dec4.kind == "retry" and dec4.format_valid is False

    # Turn 5: executor raises Python exception containing PEM secret -> system.error redacted + internal_error
    t5 = datetime(2026, 10, 27, 8, 0, 4, tzinfo=UTC)

    def boom(_req: ActionExecutionRequest) -> Any:
        raise ValueError(f"SSH bug leaked {SSH_KEY_1}")

    dec5 = dispatch_turn(
        _ollama_reply([{"id": "r5", "function": {"name": "host.now_resources", "arguments": {}}}]),
        state=run,
        session_state=work_sess,
        tools=tools,
        executor=boom,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t5", model_call_id="mc-5", ts=t5),
    )
    assert dec5.kind == "close" and dec5.close_reason == "internal_error"

    # Verify stored U02 events in SQLite
    events = store.list_events(scope_kind="session", scope_id=session_id)
    kinds = [e.kind for e in events]
    assert "tool.rejected" in kinds
    assert kinds.count("tool.started") == 3  # r2, r3, r5
    assert kinds.count("tool.finished") == 2  # r2, r3 (NOT r5!)
    assert kinds.count("system.error") == 1  # r5

    # All local_agent events bridged cleanly to U02 role="local" and contain ZERO SSH keys
    for ev in events:
        if ev.kind.startswith(("tool.", "system.")):
            assert ev.role == "local"
        serialized = json.dumps(ev.payload, ensure_ascii=False)
        assert "CANARY-KEY" not in serialized

    # Verify ModelDispatchValidationRow entries for mc-1..mc-5
    with Session(engine) as session:
        v1 = session.get(ModelDispatchValidationRow, ("session", session_id, "mc-1"))
        v2 = session.get(ModelDispatchValidationRow, ("session", session_id, "mc-2"))
        v3 = session.get(ModelDispatchValidationRow, ("session", session_id, "mc-3"))
        v5 = session.get(ModelDispatchValidationRow, ("session", session_id, "mc-5"))
        assert v1 is not None and (v1.format_valid, v1.fmt_json, v1.fmt_schema, v1.executed) == (0, 1, 0, 0)
        assert v1.first_problem is not None and json.loads(v1.first_problem)["path"] == "window.start"
        assert v2 is not None and (v2.format_valid, v2.fmt_json, v2.fmt_schema, v2.executed) == (1, 1, 1, 1)
        assert v3 is not None and (v3.format_valid, v3.fmt_json, v3.fmt_schema, v3.executed) == (1, 1, 1, 1)
        assert v5 is not None and (v5.format_valid, v5.executed) == (1, 0)

    # Verify U02/Group E replay extraction recovers exact r2 error and r3 Observation!
    rep2 = store.extract_replay_tool_record(
        session_id,
        run_id="run-u02-1",
        call_id="r2",
        expected_name="host.load_profile",
        expected_args=args2,
    )
    assert rep2.outcome == "error"
    assert rep2.error is not None and rep2.error["code"] == "invalid-param"
    assert rep2.is_fixture is True and rep2.fixture_ref == "cpu-r2"

    rep3 = store.extract_replay_tool_record(
        session_id,
        run_id="run-u02-1",
        call_id="r3",
        expected_name="host.load_profile",
        expected_args=args3,
    )
    assert rep3.outcome == "ok"
    assert rep3.observation is not None
    assert rep3.observation["period"] == {"start": "2026-10-27T00:00:00Z", "end": "2026-10-28T00:00:00Z"}
    assert rep3.is_fixture is True and rep3.fixture_ref == "cpu-r3"


def test_missing_engine_id_local_binding_and_safe_close_in_journal(tmp_path: Path) -> None:
    """Client-assigned local tool_call_id survives decode -> dispatch -> next prepare_request -> JournalStore."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'local_id.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="client")
    sink = JournalStoreDispatchSink(store, close_session_on_system_error=True)

    session_id = "sess-local-id"
    t0 = datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC)
    store.open_session(session_id, mode="work", ts=t0)

    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    run = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id="run-local-id",
        parent_call_id="del-lid",
        prompt="Замерь CPU сейчас",
        server_record={"full-desc": "Ubuntu host", "tags-full-desc": {"host": "Ubuntu"}},
        server_tags=("host",),
        server_id="srv-lid",
    )

    # Ollama omits "id" completely -> decode_ollama_reply assigns a local ID!
    msg = decode_ollama_reply(
        {
            "model": "stackhand-qwen38-27b:q8",
            "done": True,
            "done_reason": "stop",
            "message": {
                "role": "assistant",
                "content": "",
                "thinking": "T-no-id",
                "tool_calls": [{"function": {"name": "host.now_resources", "arguments": {}}}],
            },
        },
        local_id_factory=lambda: "local-fixed-001",
    )
    dec = dispatch_turn(
        Reply(message=msg, elapsed_ns=5_000),
        state=run,
        tools=tools,
        executor=lambda _req: Observation(data=[{"cpu_pct": 24}], observed_at="2026-10-27T09:00:00Z"),
        event_sink=sink,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-lid-1", ts=t0),
    )
    assert dec.kind == "continue" and dec.call_id == "local-fixed-001"
    assert dec.tool_message is not None and dec.tool_message.tool_call_id == "local-fixed-001"

    # Next turn prepare_request preserves local origin (local ID is NOT emitted as engine id on wire!)
    next_input = assemble_local_agent_input(run, instruction="LOCAL", handle_catalog=available)
    prepared = prepare_request(next_input, TEST_CONFIG)
    assistant_wire = prepared.payload["messages"][2]
    tool_wire = prepared.payload["messages"][3]
    assert "id" not in assistant_wire["tool_calls"][0]
    assert "tool_call_id" not in tool_wire
    assert tool_wire["tool_name"] == "host.now_resources"

    # JournalStore replay finds the reading by the exact client-assigned local call_id
    rep = store.extract_replay_tool_record(
        session_id,
        run_id="run-local-id",
        call_id="local-fixed-001",
        expected_name="host.now_resources",
        expected_args={},
    )
    assert rep.outcome == "ok"

    # Trigger safe close on system error -> verifies system.error + public message + session.closed
    dec_err = dispatch_turn(
        _ollama_reply([{"id": "err-1", "function": {"name": "host.now_resources", "arguments": {}}}]),
        state=run,
        tools=tools,
        executor=lambda _req: (_ for _ in ()).throw(RuntimeError("unexpected crash")),
        event_sink=sink,
        meta=TurnMetadata(turn_id="t2", model_call_id="mc-lid-2", ts=t0),
    )
    assert dec_err.kind == "close" and dec_err.close_reason == "internal_error"
    events = store.list_events(scope_kind="session", scope_id=session_id)
    assert any(e.kind == "system.error" for e in events)
    assert any(e.kind == "session.closed" and e.payload["reason"] == "internal_error" for e in events)


def test_journal_store_count_zero_text_and_quota_refusal_priority7(tmp_path: Path) -> None:
    """Real JournalStore records count=0 plain text (0/0, format_valid=0) & Priority 7 quota refusal (1/1, format_valid=1, executed=False)."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'journal_text_quota.db'}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sink = JournalStoreDispatchSink(store)

    session_id = "sess-text-quota"
    t0 = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 10, 27, 10, 0, 1, tzinfo=UTC)
    store.open_session(session_id, mode="work", ts=t0)

    tools = build_tools("local_agent", tags=("host",), handle_catalog=available)
    work_sess = WorkGraphState.start(
        thread_id=session_id,
        prompt="Проверь CPU",
        received_at=t0,
        servers=[],
    )
    run = LocalAgentRunState.new_run(
        thread_id=session_id,
        run_id="run-tq-1",
        parent_call_id="del-tq-1",
        prompt="Проверь CPU",
        server_record={"full-desc": "Ubuntu host", "tags-full-desc": {"host": "Ubuntu"}},
        server_tags=("host",),
        server_id="srv-tq-1",
    )
    run.quotas.read_remaining = 0

    # Scenario A: count=0 (plain text instead of native tool call)
    msg_text = decode_ollama_reply(
        {
            "model": "stackhand-qwen38-27b:q8",
            "done": True,
            "done_reason": "stop",
            "message": {"role": "assistant", "content": "Загрузка CPU сейчас 24 %."},
        }
    )
    dec_text = dispatch_turn(
        Reply(message=msg_text, elapsed_ns=9_000),
        state=run,
        session_state=work_sess,
        tools=tools,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t1", model_call_id="mc-text-0", ts=t0),
    )
    assert dec_text.kind == "retry"
    assert (dec_text.fmt_json, dec_text.fmt_schema, dec_text.format_valid, dec_text.executed) == (
        False,
        False,
        False,
        False,
    )

    # Scenario B: Priority 7 normal quota refusal (valid call when read_remaining == 0)
    dec_quota = dispatch_turn(
        _ollama_reply([{"id": "q-over-1", "function": {"name": "host.now_resources", "arguments": {}}}]),
        state=run,
        session_state=work_sess,
        tools=tools,
        event_sink=sink,
        meta=TurnMetadata(turn_id="t2", model_call_id="mc-quota-1", ts=t1),
    )
    assert dec_quota.kind == "retry"
    assert (dec_quota.fmt_json, dec_quota.fmt_schema, dec_quota.format_valid, dec_quota.executed) == (
        True,
        True,
        True,
        False,
    )

    # Verify both tool.rejected events and ModelDispatchValidationRow records in SQLite
    rejected = [
        e for e in store.list_events(scope_kind="session", scope_id=session_id) if e.kind == "tool.rejected"
    ]
    assert len(rejected) == 2
    assert rejected[0].model_call_id == "mc-text-0"
    assert rejected[0].call_id is None
    assert rejected[0].payload["format_valid"] is False
    assert rejected[0].payload["fmt_json"] is False
    assert rejected[0].payload["fmt_schema"] is False
    assert rejected[0].payload["executed"] is False
    assert rejected[0].payload["reason"] == "call_count_zero"

    assert rejected[1].model_call_id == "mc-quota-1"
    assert rejected[1].call_id == "q-over-1"
    assert rejected[1].payload["format_valid"] is True
    assert rejected[1].payload["fmt_json"] is True
    assert rejected[1].payload["fmt_schema"] is True
    assert rejected[1].payload["executed"] is False
    assert rejected[1].payload["reason"] == "quota_exceeded"
    assert rejected[1].payload["used"] == 20
    assert rejected[1].payload["limit"] == 20

    with Session(engine) as session:
        row_text = session.get(ModelDispatchValidationRow, ("session", session_id, "mc-text-0"))
        row_quota = session.get(ModelDispatchValidationRow, ("session", session_id, "mc-quota-1"))
        assert row_text is not None
        assert (row_text.format_valid, row_text.fmt_json, row_text.fmt_schema, row_text.executed) == (
            0,
            0,
            0,
            0,
        )
        assert row_quota is not None
        assert (row_quota.format_valid, row_quota.fmt_json, row_quota.fmt_schema, row_quota.executed) == (
            1,
            1,
            1,
            0,
        )



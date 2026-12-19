from datetime import date
from unittest.mock import AsyncMock

import httpx
from langchain_core.messages import AIMessage
from langchain_core.messages.tool import tool_call

from stackhand.app.config import AppRuntimeConfig
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.production import create_production_app
from stackhand.handles.results import HandleError
from stackhand.inference.scripted import ScriptedAttemptClient
from stackhand.inference.types import Reply


async def test_baseline_reads_once_and_uses_two_native_turns_through_session_api(tmp_path):
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'baseline.sqlite'}")
    create_schema(engine)
    client = ScriptedAttemptClient([
        Reply(AIMessage(content="", tool_calls=[
            tool_call(name="host.now_resources", args={"server_id": "srv-baseline"}, id="read-1"),
            tool_call(name="host.now_resources", args={"server_id": "srv-gone"}, id="read-2"),
        ]), elapsed_ns=1),
        Reply(AIMessage(content="", tool_calls=[
            tool_call(name="answer-user", args={"text": "Данные недоступны."}, id="answer-1"),
        ]), elapsed_ns=1),
    ])
    executor = AsyncMock()
    executor.execute.return_value = HandleError(
        code="infra", subcode="timeout", comment="Не получено наблюдение.", example="Повторите позже.",
    )
    app = create_production_app(
        AppRuntimeConfig(env="client", architecture="baseline"), engine=engine,
        attempt_client=client, handle_executor=executor, work_host_reader_factory=lambda *_: object(),
    )
    production = app.state.production
    intent = production.server_repo.create_install_intent(
        operation_id="op-baseline", session_id="sess-seed", card_revision=1,
        manifest_version="v0.4-min", conn_ip="192.0.2.11", conn_user="ops",
        ssh_key="test-key", server_name="Проверка", short_desc="Тестовый сервер",
        full_desc="Исходное назначение сервера.", tags=["host"],
        tags_short_desc={"host": "Хост"}, tags_full_desc={"host": "Linux-хост"},
        inspected_on=date(2026, 12, 19), server_id="srv-baseline",
    )
    production.server_repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as http:
        session = (await http.post("/sessions", json={"mode": "work", "command_id": "create-1"})).json()
        url = f"/sessions/{session['session_id']}"
        snapshot = (await http.get(url)).json()
        result = await http.post(url + "/input", json={
            "command_id": "prompt-1",
            "input": {"kind": "prompt", "wait_id": snapshot["pending"]["id"], "text": "Проверь нагрузку"},
        })
        assert result.status_code == 200, result.text
        await production.session_manager.wait_for_background_step(session["session_id"])

    executor.execute.assert_awaited_once()
    events = production.journal.list_events(scope_kind="session", scope_id=session["session_id"])
    assert any(event.kind == "message" and event.payload.get("text") == "Данные недоступны." for event in events)
    assert [event.payload.get("phase") for event in events if event.kind == "model.started"] == [
        "planning", "analysis",
    ]
    assert [event.server_id for event in events if event.kind == "tool.started"] == [
        "srv-baseline",
    ]
    assert any(
        event.kind == "tool.rejected" and event.server_id == "srv-gone"
        and event.payload["reason"] == "server_unavailable"
        for event in events
    )

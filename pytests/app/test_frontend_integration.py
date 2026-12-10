"""U-P4-T01 (FastAPI static SPA serving + REST/SSE on 127.0.0.1) and U-P4-T13 (A-03 + I-4 + H-P2 + U)."""

from __future__ import annotations

import asyncio
import json
import re
import socket
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    ActionExecutionRequest,
    DelegateRequest,
    JournalStoreDispatchSink,
    LocalAgentRunState,
    SessionBudgetRegistry,
    TurnMetadata,
    WorkGraphDeps,
    adispatch_turn,
    assemble_local_agent_input,
    build_tools,
    build_work_graph,
    load_orchestrator_prompt,
)
from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    LangGraphSessionRunner,
    WorkScriptStep,
    build_scripted_work_graph,
)
from stackhand.app.journal import JournalStore
from stackhand.app.servers import ServerRepository
from stackhand.app.sessions import SessionManager
from stackhand.handles import (
    HandleExecutor,
    HostRuntimeContext,
    Observation,
    available,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    JournalStoreTurnObserver,
    ScriptedAttemptClient,
    ScriptedProvenance,
    SessionCallBudget,
    TurnContext,
    TurnRunner,
    load_text_token_counter,
    make_scripted_tool_reply,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FRONTEND_DIST = _REPO_ROOT / "frontend" / "dist"


async def _wait_for_snapshot(
    client: httpx.AsyncClient,
    session_id: str,
    predicate: Any,
    *,
    journal: JournalStore | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout_s
    last: dict[str, Any] = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/sessions/{session_id}")
        assert resp.status_code == 200
        last = resp.json()
        if predicate(last):
            return last
        if last.get("closed") is not None and last["closed"].get("reason") == "internal_error":
            err_events = (
                [ev.payload for ev in journal.list_events(scope_kind="session", scope_id=session_id, kind="system.error")]
                if journal is not None
                else []
            )
            raise AssertionError(f"Session failed with internal_error: {err_events!r}; snapshot={last!r}")
        await asyncio.sleep(0.03)
    raise AssertionError(f"Timed out waiting for session state; last={last!r}")


async def test_u_p4_t01_fastapi_serves_built_spa_with_rest_and_sse(tmp_path: Path) -> None:
    """U-P4-T01: Built `frontend/dist` served from FastAPI on 127.0.0.1 alongside REST & SSE."""
    assert (_FRONTEND_DIST / "index.html").is_file(), (
        "Run `(cd frontend && npm run build)` before running U-P4-T01 integration check"
    )

    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 'u_p4_t01.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="client")

    intent = repo.create_install_intent(
        operation_id="op-t01-web",
        session_id="add-t01-web",
        card_revision=1,
        manifest_version="v0.4-min",
        conn_ip="10.0.1.12",
        conn_user="ops",
        ssh_key="-----BEGIN OPENSSH PRIVATE KEY-----\nT01_KEY\n-----END OPENSSH PRIVATE KEY-----",
        server_name="web-01",
        short_desc="Основной сайт компании",
        full_desc="Ubuntu 24.04 + nginx",
        tags=["host", "web"],
        tags_short_desc={"host": "Ubuntu 24.04", "web": "Nginx"},
        tags_full_desc={"host": "Ubuntu 24.04 LTS", "web": "Nginx 1.24"},
        inspected_on=date(2026, 12, 10),
        server_id="srv-t01-web",
    )
    repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)

    work_graph = build_scripted_work_graph(
        [
            WorkScriptStep(
                action="close",
                status_text="Читаю описания серверов…",
                assistant_reply_before_close="На web-01 (10.0.1.12) работает основной сайт компании.",
                close_reason="answer_limit",
                text="Лимит исчерпан, попробуйте снова",
            )
        ]
    )
    runner = LangGraphSessionRunner(work_graph=work_graph)
    mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)
    app = create_app(
        engine=engine,
        server_repo=repo,
        journal=journal,
        session_manager=mgr,
        static_dir=_FRONTEND_DIST,
    )

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(16)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])

    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    )
    serve_task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started

        base = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base, timeout=10.0) as client:
            # 1. GET / serves built production SPA HTML (no demo chrome!)
            html_res = await client.get("/")
            assert html_res.status_code == 200
            assert "text/html" in html_res.headers["content-type"]
            assert '<div id="root"></div>' in html_res.text
            assert "<title>Stackhand</title>" in html_res.text
            assert "demoBar" not in html_res.text

            # 2. Built JS & CSS assets load HTTP 200 on the same origin
            asset_paths = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html_res.text)
            assert len(asset_paths) >= 2
            for asset_path in asset_paths:
                asset_res = await client.get(asset_path)
                assert asset_res.status_code == 200
                assert len(asset_res.content) > 100

            # 3. REST /servers works on the same port
            srv_res = await client.get("/servers")
            assert srv_res.status_code == 200
            assert srv_res.headers["cache-control"] == "no-store"
            assert srv_res.json() == [
                {"server_id": "srv-t01-web", "server_name": "web-01", "ip": "10.0.1.12"}
            ]

            # 4. REST /sessions + SSE /sessions/{sid}/events work on the same port
            c_res = await client.post("/sessions", json={"mode": "work", "command_id": "t01-c1"})
            assert c_res.status_code == 200
            sid = c_res.json()["session_id"]
            init_snap = (await client.get(f"/sessions/{sid}")).json()

            in_res = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t01-p1",
                    "input": {
                        "kind": "prompt",
                        "wait_id": init_snap["pending"]["id"],
                        "text": "Где стоит основной сайт?",
                    },
                },
            )
            assert in_res.status_code == 200

            sse_events: list[tuple[str, str, dict[str, Any]]] = []
            async with client.stream("GET", f"/sessions/{sid}/events?after=0") as stream:
                assert stream.status_code == 200
                assert "text/event-stream" in stream.headers["content-type"]
                ev_id = ""
                ev_type = ""
                async for line in stream.aiter_lines():
                    if line.startswith("id: "):
                        ev_id = line[4:].strip()
                    elif line.startswith("event: "):
                        ev_type = line[7:].strip()
                    elif line.startswith("data: "):
                        sse_events.append((ev_id, ev_type, json.loads(line[6:])))
                        if ev_type == "closed":
                            break

            event_kinds = [k for _, k, _ in sse_events]
            assert "message" in event_kinds
            assert event_kinds[-1] == "closed"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=5.0)
        sock.close()
        await mgr.shutdown()
        engine.dispose()


async def test_u_p4_t13_cross_group_a03_i4_hp2_work_query_with_registry_navigation(
    tmp_path: Path,
) -> None:
    """U-P4-T13: Real A-03 work_graph + I-4 ScriptedAttemptClient + H-P2 host.now_resources over AsyncSSH + U.

    Sends a live resource query, navigates to GET /servers & GET /servers/{id} WHILE the query is executing,
    then returns to the chat session and verifies:
    - Feed contains Russian answer with human source, observation timestamp, and measured CPU/RAM.
    - JournalStore records exact `tool.finished` for `host.now_resources` (executed ONCE).
    - Navigation during background work caused ZERO duplicate queries and ZERO SSH key / thinking leaks.
    """
    db_path = tmp_path / "u_p4_t13.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval", series_id="u-p4-t13")

    thinking_canary = "T13_INTERNAL_THINKING_DO_NOT_LEAK"
    handle_entered = asyncio.Event()
    release_handle = asyncio.Event()
    handle_call_count = 0

    async with FixtureHost(allowed_user="reader") as ssh_host:
        ssh_host.sequential_file_bytes["/proc/stat"] = [
            b"cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 50 0 25 400 25 0 0 0 0 0\n",
            b"cpu  140 0 70 910 80 0 0 0 0 0\ncpu0 70 0 35 455 40 0 0 0 0 0\n",
        ]
        ssh_host.write_fixture_file(
            "/proc/meminfo",
            "MemTotal:       4000000 kB\nMemAvailable:   1000000 kB\n",
        )
        ssh_host.exact_commands[
            "/usr/bin/ps -eo pid=,comm=,%cpu=,%mem=,rss=,user= --sort=-%cpu --no-headers"
        ] = (0, "4210 nginx 28.4 6.2 128000 www-data\n", "")

        ssh_key_pem = ssh_host.user_key.export_private_key().decode("utf-8")
        key_canary = next(
            ln.strip()
            for ln in ssh_key_pem.splitlines()
            if ln.strip() and not ln.startswith("-----")
        )

        intent = repo.create_install_intent(
            operation_id="op-t13-web",
            session_id="add-t13-web",
            card_revision=1,
            manifest_version="h07-v1",
            conn_ip="127.0.0.1",
            conn_user="reader",
            ssh_key=ssh_key_pem,
            server_name="web-01",
            short_desc="Основной веб-сервер сайта компании",
            full_desc="Ubuntu 24.04; 4 vCPU, 4 GiB RAM; nginx.",
            tags=["host", "web"],
            tags_short_desc={"host": "Ubuntu 24.04 LTS", "web": "Nginx сайта"},
            tags_full_desc={"host": "Детали хоста web-01", "web": "Конфиг /etc/nginx"},
            inspected_on=date(2026, 12, 10),
            server_id="srv-t13-web",
        )
        repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)

        handle_executor = HandleExecutor()
        token_counter = load_text_token_counter(QWEN38_27B_PROFILE)
        config = QWEN38_27B_PROFILE.to_model_config(seed=13)
        prov = ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref="u-p4-t13/work-query",
            test_id="U-P4-T13",
            test_hash="1" * 64,
            variant="A",
        )
        gate = ContextBudgetGate(QWEN38_27B_PROFILE)

        # Local-agent I-4 scripted model executing real A02/A05 + H-P2 `host.now_resources` -> `answer`
        local_scripted = ScriptedAttemptClient(
            [
                make_scripted_tool_reply(
                    "host.now_resources",
                    {},
                    thinking=thinking_canary,
                    call_id="t13-local-h1",
                ),
                make_scripted_tool_reply(
                    "answer",
                    {
                        "text": (
                            "Разовая проверка ресурсов web-01 (2026-12-10 06:10 UTC): "
                            "CPU 30.0 %, RAM 75.0 %, топ-процесс nginx."
                        )
                    },
                    thinking=thinking_canary,
                    call_id="t13-local-ans",
                ),
            ],
            config=config,
            provenance=prov,
        )

        # Orchestrator I-4 scripted model for real A-03 `build_work_graph`
        orch_scripted = ScriptedAttemptClient(
            [
                make_scripted_tool_reply(
                    "delegate",
                    {
                        "server-name": "web-01",
                        "prompt": "Проверь текущую загрузку CPU и памяти прямо сейчас.",
                    },
                    thinking=thinking_canary,
                    call_id="t13-orch-del",
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По разовой проверке ресурсов сервера web-01 на 2026-12-10 06:10 UTC: "
                            "загрузка CPU составила 30 %, памяти — 75 %, больше всего нагружает nginx."
                        )
                    },
                    thinking=thinking_canary,
                    call_id="t13-orch-ans",
                ),
            ],
            config=config,
            provenance=prov,
        )

        dispatch_sink = JournalStoreDispatchSink(journal)
        turn_observer = JournalStoreTurnObserver(journal)

        async def _t13_delegate_handler(req: DelegateRequest) -> str:
            nonlocal handle_call_count
            target_server_id = req.target.server_id
            assert target_server_id == "srv-t13-web"

            # Pause briefly at entry so test navigates to Servers & Detail WHILE query is executing!
            handle_entered.set()
            await asyncio.wait_for(release_handle.wait(), timeout=5.0)

            reader = ssh_host.make_reader()
            await reader.before_delegate(timeout_s=5.0)

            local_proj = repo.get_local_agent_projection(target_server_id)
            run_state = LocalAgentRunState.new_run(
                thread_id=req.session_id,
                run_id=f"run-{req.call_id}",
                parent_call_id=req.call_id,
                prompt=req.prompt,
                server_record=local_proj,
                server_tags=local_proj.tags,
                server_id=target_server_id,
            )
            local_tools = build_tools("local_agent", tags=local_proj.tags, handle_catalog=available)
            local_budget = SessionCallBudget(100)
            local_runner = TurnRunner(
                attempt_client=local_scripted,
                context_gate=gate,
                observer=turn_observer,
            )

            async def _exec_local_action(act_req: ActionExecutionRequest) -> Any:
                nonlocal handle_call_count
                if act_req.name == "host.now_resources":
                    handle_call_count += 1
                    ctx = HostRuntimeContext(
                        count_tokens=token_counter,
                        token_limit=2000,
                        cpu_sample_interval_s=0.0,
                        clock=lambda: datetime(2026, 12, 10, 6, 10, 0, tzinfo=UTC),
                    )
                    res = await handle_executor.execute(
                        "host.now_resources",
                        act_req.arguments,
                        reader,
                        ctx,
                        role="local",
                        tags=local_proj.tags,
                    )
                    assert isinstance(res, Observation)
                    assert res.data[0]["cpu_pct"] == 30.0
                    assert res.data[0]["mem_pct"] == 75.0
                    return res
                return act_req.arguments.get("text", "")

            # Turn 1: local agent invokes real `host.now_resources` -> logged to JournalStore!
            t1_input = assemble_local_agent_input(
                run_state,
                instruction="Локальный агент чтения.",
                handle_catalog=available,
            )
            t1_out = await local_runner.run_turn(
                t1_input,
                context=TurnContext(
                    session_id=req.session_id,
                    role="local",
                    turn_id="t13-local-t1",
                    model_call_id="mc-t13-local-1",
                    run_id=run_state.run_id,
                    parent_call_id=req.call_id,
                    server_id=target_server_id,
                    env="eval",
                    is_fixture=True,
                    fixture_ref=prov.to_fixture_ref(),
                ),
                admission=local_budget,
            )
            dec1 = await adispatch_turn(
                t1_out,
                state=run_state,
                tools=local_tools,
                executor=_exec_local_action,
                event_sink=dispatch_sink,
                meta=TurnMetadata(
                    session_id=req.session_id,
                    turn_id="t13-local-t1",
                    model_call_id="mc-t13-local-1",
                    run_id=run_state.run_id,
                    parent_call_id=req.call_id,
                    server_id=target_server_id,
                    is_fixture=True,
                    fixture_ref=prov.to_fixture_ref(),
                ),
            )
            assert dec1.kind == "continue"

            # Turn 2: local agent synthesizes `answer`
            t2_input = assemble_local_agent_input(
                run_state,
                instruction="Локальный агент чтения.",
                handle_catalog=available,
            )
            t2_out = await local_runner.run_turn(
                t2_input,
                context=TurnContext(
                    session_id=req.session_id,
                    role="local",
                    turn_id="t13-local-t2",
                    model_call_id="mc-t13-local-2",
                    run_id=run_state.run_id,
                    parent_call_id=req.call_id,
                    server_id=target_server_id,
                    env="eval",
                    is_fixture=True,
                    fixture_ref=prov.to_fixture_ref(),
                ),
                admission=local_budget,
            )
            dec2 = await adispatch_turn(
                t2_out,
                state=run_state,
                tools=local_tools,
                executor=_exec_local_action,
                event_sink=dispatch_sink,
                meta=TurnMetadata(
                    session_id=req.session_id,
                    turn_id="t13-local-t2",
                    model_call_id="mc-t13-local-2",
                    run_id=run_state.run_id,
                    parent_call_id=req.call_id,
                    server_id=target_server_id,
                    is_fixture=True,
                    fixture_ref=prov.to_fixture_ref(),
                ),
            )
            assert dec2.kind == "finish_run"
            return str(dec2.result_content or (dec2.arguments or {}).get("text", ""))

        work_deps = WorkGraphDeps(
            turn_runner=TurnRunner(orch_scripted, gate),
            delegate_handler=_t13_delegate_handler,
            instruction=load_orchestrator_prompt(),
            budget_registry=SessionBudgetRegistry(),
            server_resolver=repo,
            env="eval",
            is_fixture=True,
            fixture_ref=prov.to_fixture_ref(),
        )
        work_graph = build_work_graph(work_deps)
        runner = LangGraphSessionRunner(work_graph=work_graph)
        mgr = SessionManager(server_repo=repo, journal=journal, runner=runner)
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            session_manager=mgr,
            static_dir=_FRONTEND_DIST if _FRONTEND_DIST.is_dir() else None,
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Start work chat and send resource measurement query
            c_res = await client.post("/sessions", json={"mode": "work", "command_id": "t13-create"})
            assert c_res.status_code == 200
            sid = c_res.json()["session_id"]
            snap0 = (await client.get(f"/sessions/{sid}")).json()

            p_res = await client.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "t13-prompt",
                    "input": {
                        "kind": "prompt",
                        "wait_id": snap0["pending"]["id"],
                        "text": "Какая сейчас загрузка CPU и памяти на web-01?",
                    },
                },
            )
            assert p_res.status_code == 200

            # 2. Wait until background delegate is actively executing, then navigate to Servers & Detail!
            await asyncio.wait_for(handle_entered.wait(), timeout=5.0)

            list_res = await client.get("/servers")
            assert list_res.status_code == 200
            assert list_res.json() == [
                {"server_id": "srv-t13-web", "server_name": "web-01", "ip": "127.0.0.1"}
            ]

            detail_res = await client.get("/servers/srv-t13-web")
            assert detail_res.status_code == 200
            assert detail_res.json()["server_name"] == "web-01"
            assert detail_res.json()["tags"] == ["host", "web"]
            assert key_canary not in detail_res.text

            # 3. Release background execution and return to active chat
            release_handle.set()

            final_snap = await _wait_for_snapshot(
                client,
                sid,
                lambda s: any(
                    ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "assistant"
                    for ev in s["events"]
                ),
                journal=journal,
            )
            assistant_msgs = [
                ev["data"]["text"]
                for ev in final_snap["events"]
                if ev["data"]["kind"] == "message" and ev["data"]["speaker"] == "assistant"
            ]
            assert len(assistant_msgs) == 1
            answer = assistant_msgs[0]
            assert "разовой проверке ресурсов" in answer.lower()
            assert "2026-12-10 06:10 UTC" in answer
            assert "30 %" in answer
            assert "75 %" in answer
            assert "host.now_resources" not in answer
            assert thinking_canary not in json.dumps(final_snap, ensure_ascii=False)
            assert key_canary not in json.dumps(final_snap, ensure_ascii=False)

            # 4. Verify JournalStore contains exact `tool.finished` for `host.now_resources` (executed ONCE!)
            tool_finished = journal.list_events(
                scope_kind="session",
                scope_id=sid,
                kind="tool.finished",
            )
            tool_names = [ev.payload.get("name") or ev.payload.get("tool") for ev in tool_finished]
            assert "host.now_resources" in tool_names
            assert tool_names.count("host.now_resources") == 1
            assert handle_call_count == 1
            orch_scripted.assert_complete()
            local_scripted.assert_complete()

        await mgr.shutdown()
    engine.dispose()

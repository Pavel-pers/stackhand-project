"""Acceptance tests for Group U U-P2 real HTTP/TCP SSE streaming & replay (U-P2-T10)."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import uvicorn

from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import (
    LangGraphSessionRunner,
    WorkScriptStep,
    build_scripted_work_graph,
)


@asynccontextmanager
async def _run_live_uvicorn(app: Any) -> AsyncIterator[str]:
    """Run ``app`` on a real ephemeral localhost TCP socket inside the current event loop."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(64)
    sock.setblocking(False)
    port = int(sock.getsockname()[1])

    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    serve_task = asyncio.create_task(server.serve(sockets=[sock]))

    try:
        for _ in range(100):
            if server.started:
                break
            await asyncio.sleep(0.02)
        assert server.started, "Uvicorn test server failed to start."
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=5.0)
        sock.close()


async def _iter_sse_frames(response: httpx.Response) -> AsyncIterator[dict[str, Any]]:
    """Parse standard SSE frames (`id`, `event`, `data`) from a streaming HTTP response."""
    event_id: str | None = None
    event_name: str | None = None
    data_lines: list[str] = []

    async for raw_line in response.aiter_lines():
        line = raw_line.rstrip("\r")
        if line == "":
            if data_lines:
                yield {
                    "id": int(event_id) if event_id is not None else None,
                    "event": event_name,
                    "data": json.loads("\n".join(data_lines)),
                }
            event_id = None
            event_name = None
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("id:"):
            event_id = line[3:].strip()
        elif line.startswith("event:"):
            event_name = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].lstrip(" "))


async def test_u_p2_t10_real_uvicorn_sse_replay_disconnect_last_event_id_priority_and_invalid_409(
    tmp_path: Path,
) -> None:
    """U-P2-T10: Real TCP/HTTP SSE replay after cursor N, mid-stream disconnect without cancelling
    background work, reconnect with Last-Event-ID priority over after=0, and 409 on invalid cursors.
    """
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't10.sqlite'}")
    create_schema(engine)

    entered_step = asyncio.Event()
    allow_emit_status_and_msg = asyncio.Event()
    status_and_msg_emitted = asyncio.Event()
    allow_close = asyncio.Event()

    work_graph = build_scripted_work_graph(
        steps=(
            WorkScriptStep(
                action="close",
                status_text="Собираю данные по серверу…",
                assistant_reply_before_close="Все службы работают штатно.",
                close_reason="answer_limit",
                text="Достигнут лимит ответов в чате.",
                on_entered=entered_step,
                wait_before_emit=allow_emit_status_and_msg,
                on_after_emit=status_and_msg_emitted,
                wait_after_emit=allow_close,
            ),
        )
    )
    runner = LangGraphSessionRunner(work_graph=work_graph)
    app = create_app(engine=engine, runner=runner, sse_keepalive_seconds=2.0)

    async with _run_live_uvicorn(app) as base_url, httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(10.0),
    ) as client:
        # 1. Create work session and send prompt.
        sid = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-t10-create"})
        ).json()["session_id"]
        w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]

        r_prompt = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-t10-prompt",
                "input": {"kind": "prompt", "wait_id": w0, "text": "Проверь состояние служб"},
            },
        )
        assert r_prompt.status_code == 200
        await asyncio.wait_for(entered_step.wait(), timeout=3.0)

        # 2. Obtain consistent snapshot at cursor N BEFORE status & assistant reply arrive.
        snap_n = (await client.get(f"/sessions/{sid}")).json()
        cursor_n = snap_n["cursor"]
        assert cursor_n >= 1
        assert snap_n["closed"] is None

        # 3. Allow status (N+1) and assistant message (N+2) to arrive BEFORE SSE connects!
        allow_emit_status_and_msg.set()
        await asyncio.wait_for(status_and_msg_emitted.wait(), timeout=3.0)

        # 4. Open REAL streaming SSE connection with `after=N` -> receives both missed events in order,
        #    then deliberately disconnect TCP stream BEFORE `closed` arrives!
        first_batch: list[dict[str, Any]] = []
        async with client.stream("GET", f"/sessions/{sid}/events?after={cursor_n}") as stream1:
            assert stream1.status_code == 200
            assert stream1.headers["content-type"].startswith("text/event-stream")
            async for frame in _iter_sse_frames(stream1):
                first_batch.append(frame)
                if len(first_batch) == 2:
                    # Deliberately disconnect mid-stream BEFORE `closed`!
                    break

        assert len(first_batch) == 2
        assert first_batch[0]["id"] == cursor_n + 1
        assert first_batch[0]["event"] == "status"
        assert first_batch[0]["data"] == {
            "kind": "status",
            "text": "Собираю данные по серверу…",
            "can_stop": True,
        }
        assert first_batch[1]["id"] == cursor_n + 2
        assert first_batch[1]["event"] == "message"
        assert first_batch[1]["data"]["speaker"] == "assistant"
        assert first_batch[1]["data"]["text"] == "Все службы работают штатно."
        assistant_msg_id = first_batch[1]["data"]["message_id"]
        last_received_id = first_batch[1]["id"]

        # 5. Verify SSE disconnect did NOT cancel the background task!
        snap_mid = (await client.get(f"/sessions/{sid}")).json()
        assert snap_mid["closed"] is None
        assert (await client.get("/sessions")).json()["active_session_id"] == sid

        # 6. Reconnect with `Last-Event-ID: {last_received_id}` AND stale `after=0` query param
        #    to prove Last-Event-ID takes strict priority over `after`!
        second_batch: list[dict[str, Any]] = []

        async def _release_close_shortly() -> None:
            await asyncio.sleep(0.05)
            allow_close.set()

        releaser = asyncio.create_task(_release_close_shortly())
        try:
            async with client.stream(
                "GET",
                f"/sessions/{sid}/events?after=0",
                headers={"Last-Event-ID": str(last_received_id)},
            ) as stream2:
                assert stream2.status_code == 200
                async for frame in _iter_sse_frames(stream2):
                    second_batch.append(frame)
        finally:
            await releaser

        # Verify ZERO duplicates of status or already-received assistant message, and closed arrived!
        assert len(second_batch) >= 2
        assert all(f["id"] > last_received_id for f in second_batch)
        assert all(f["data"].get("message_id") != assistant_msg_id for f in second_batch)
        assert all(f["event"] != "status" for f in second_batch)
        assert second_batch[-2]["event"] == "message"
        assert second_batch[-2]["data"]["speaker"] == "system"
        assert second_batch[-1]["event"] == "closed"
        assert second_batch[-1]["data"] == {"kind": "closed", "reason": "answer_limit"}

        final_cursor = second_batch[-1]["id"]
        assert isinstance(final_cursor, int)

        # 7. Verify ALL invalid cursor shapes return 409 (and unknown session returns 404).
        for url, hdrs in (
            (f"/sessions/{sid}/events?after=-1", {}),
            (f"/sessions/{sid}/events?after=not-an-int", {}),
            (f"/sessions/{sid}/events?after={final_cursor + 1}", {}),
            (f"/sessions/{sid}/events", {"Last-Event-ID": "not-an-int"}),
            (f"/sessions/{sid}/events", {"Last-Event-ID": "-2"}),
            (f"/sessions/{sid}/events", {"Last-Event-ID": str(final_cursor + 1)}),
        ):
            bad_res = await client.get(url, headers=hdrs)
            assert bad_res.status_code == 409, f"Expected 409 for {url} {hdrs}, got {bad_res.status_code}"
            assert bad_res.json()["code"] == "invalid_cursor"

        not_found_res = await client.get("/sessions/sess-nonexistent-t10/events?after=0")
        assert not_found_res.status_code == 404
        assert not_found_res.json()["code"] == "session_not_found"

    engine.dispose()


async def test_sse_disconnect_preserves_open_question_wait_and_snapshot_consistency(
    tmp_path: Path,
) -> None:
    """Invariant 1: SSE disconnect preserves open wait_id; snapshot immediately reflects question wait."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't10_wait.sqlite'}")
    create_schema(engine)

    work_graph = build_scripted_work_graph(
        steps=(
            WorkScriptStep(
                action="question",
                status_text="Готовлю уточнение…",
                text="Уточните имя сервера",
                options=("web-1", "web-2"),
            ),
            WorkScriptStep(
                action="close",
                assistant_reply_before_close="Проверил web-1, ошибок нет.",
                close_reason="answer_limit",
                text="Чат завершён.",
            ),
        )
    )
    app = create_app(engine=engine, runner=LangGraphSessionRunner(work_graph=work_graph))

    async with _run_live_uvicorn(app) as base_url, httpx.AsyncClient(
        base_url=base_url,
        timeout=httpx.Timeout(10.0),
    ) as client:
        sid = (
            await client.post("/sessions", json={"mode": "work", "command_id": "cmd-w-1"})
        ).json()["session_id"]
        w0 = (await client.get(f"/sessions/{sid}")).json()["pending"]["id"]

        await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-w-p1",
                "input": {"kind": "prompt", "wait_id": w0, "text": "Есть ошибки?"},
            },
        )

        # Stream until question event arrives, immediately verify snapshot already has pending.id, then disconnect!
        question_wait_id: str | None = None
        async with client.stream("GET", f"/sessions/{sid}/events?after=0") as stream:
            assert stream.status_code == 200
            async for frame in _iter_sse_frames(stream):
                if frame["event"] == "question":
                    question_wait_id = frame["data"]["wait_id"]
                    snap_on_sse = (await client.get(f"/sessions/{sid}")).json()
                    assert snap_on_sse["pending"] == {
                        "id": question_wait_id,
                        "kind": "question",
                    }
                    break

        assert question_wait_id is not None

        # After disconnect, open wait_id is preserved and accepts reply to finish session!
        snap_after_disc = (await client.get(f"/sessions/{sid}")).json()
        assert snap_after_disc["pending"] == {"id": question_wait_id, "kind": "question"}

        r_rep = await client.post(
            f"/sessions/{sid}/input",
            json={
                "command_id": "cmd-w-r1",
                "input": {"kind": "reply", "wait_id": question_wait_id, "text": "web-1"},
            },
        )
        assert r_rep.status_code == 200
        await app.state.services.session_manager.wait_for_background_step(sid)
        final_snap = (await client.get(f"/sessions/{sid}")).json()
        assert final_snap["closed"] == {"kind": "closed", "reason": "answer_limit"}

    engine.dispose()

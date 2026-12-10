"""Acceptance tests for OpenAPI export, openapi-typescript codegen, tsc --noEmit, and URL encoding (U-P2-T16)."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
from datetime import date
from pathlib import Path
from urllib.parse import quote

import httpx
import uvicorn

from stackhand.app.api import create_app
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.openapi_export import (
    build_openapi_schema,
    build_protocol_examples,
    export_openapi_schema,
)
from stackhand.app.servers import ServerRepository

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FRONTEND_DIR = _REPO_ROOT / "frontend"


def test_u_p2_t16_openapi_regen_typescript_compile_and_protocol_examples(tmp_path: Path) -> None:
    """U-P2-T16 (Part 1): Re-export OpenAPI, regenerate TS via openapi-typescript, compile with tsc --noEmit."""
    # 1. Verify committed frontend/openapi.json is up to date with live FastAPI app.
    live_schema = build_openapi_schema()
    committed_openapi = _FRONTEND_DIR / "openapi.json"
    assert committed_openapi.is_file(), "frontend/openapi.json must be exported and committed"
    assert json.loads(committed_openapi.read_text(encoding="utf-8")) == live_schema

    # Confirm all 5 shared SSE/snapshot event schemas and all 4 strict server schemas exist.
    schemas = live_schema["components"]["schemas"]
    for required_schema in (
        "ServerListItem",
        "ServerDetailResponse",
        "ServerNotFoundErrorResponse",
        "ServerReadErrorResponse",
        "StatusEventData",
        "QuestionEventData",
        "CardEventData",
        "MessageEventData",
        "ClosedEventData",
        "PublicEventData",
        "PublicEventEnvelope",
        "SessionSnapshotResponse",
        "ChatRegistryResponse",
        "CommandReceipt",
        "SessionInputRequest",
    ):
        assert required_schema in schemas, f"Missing OpenAPI schema {required_schema}"

    # 2. Re-export OpenAPI JSON & re-run openapi-typescript into tmp_path and confirm zero drift!
    tmp_openapi = export_openapi_schema(tmp_path / "openapi.json")
    tmp_generated_ts = tmp_path / "generated.ts"
    openapi_ts_bin = _FRONTEND_DIR / "node_modules" / ".bin" / "openapi-typescript"
    assert openapi_ts_bin.exists(), "openapi-typescript binary must exist in frontend/node_modules/.bin"

    gen_proc = subprocess.run(
        [str(openapi_ts_bin), str(tmp_openapi), "-o", str(tmp_generated_ts)],
        cwd=str(_FRONTEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    assert gen_proc.returncode == 0, f"openapi-typescript failed:\n{gen_proc.stdout}\n{gen_proc.stderr}"

    committed_generated = _FRONTEND_DIR / "src" / "api" / "generated.ts"
    assert committed_generated.is_file(), "frontend/src/api/generated.ts must exist"
    assert tmp_generated_ts.read_text(encoding="utf-8") == committed_generated.read_text(encoding="utf-8")

    # 3. Compile frontend TypeScript test client with strict `tsc --noEmit` -> exit 0, zero errors!
    api_typecheck_path = _FRONTEND_DIR / "src" / "__tests__" / "api_typecheck.ts"
    assert api_typecheck_path.is_file(), "frontend/src/__tests__/api_typecheck.ts must exist"
    assert not (_FRONTEND_DIR / "src" / "api" / "typecheck_client.ts").exists(), (
        "Legacy frontend/src/api/typecheck_client.ts must not live under production src/api/"
    )

    tsc_bin = _FRONTEND_DIR / "node_modules" / ".bin" / "tsc"
    assert tsc_bin.exists(), "tsc binary must exist in frontend/node_modules/.bin"

    tsc_proc = subprocess.run(
        [str(tsc_bin), "--noEmit", "--listFiles"],
        cwd=str(_FRONTEND_DIR),
        capture_output=True,
        text=True,
        check=False,
    )
    assert tsc_proc.returncode == 0, f"tsc --noEmit failed:\n{tsc_proc.stdout}\n{tsc_proc.stderr}"
    checked_files = {
        Path(line.strip()).resolve()
        for line in tsc_proc.stdout.splitlines()
        if line.strip()
    }
    assert api_typecheck_path.resolve() in checked_files, (
        "tsc --noEmit must actively typecheck frontend/src/__tests__/api_typecheck.ts"
    )

    # 4. Verify Node JS encodeURIComponent("A+б?#") matches single-segment encoding!
    node_proc = subprocess.run(
        ["node", "-e", "process.stdout.write('/servers/' + encodeURIComponent('A+б?#'))"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert node_proc.stdout == "/servers/A%2B%D0%B1%3F%23"

    # 5. Verify canonical protocol handoff examples for A-03..A-06 cover all kinds.
    examples = build_protocol_examples()
    assert set(examples["waits"].keys()) == {"prompt", "question", "card"}
    assert set(examples["inputs"].keys()) == {"prompt", "reply", "remark", "confirm", "decline", "stop"}
    assert [ev["data"]["kind"] for ev in examples["events"]] == [
        "status",
        "question",
        "card",
        "message",
        "closed",
    ]


async def test_u_p2_t16_single_segment_url_encoding_preserves_case_and_special_chars(
    tmp_path: Path,
) -> None:
    """U-P2-T16 (Part 2): Fetch server with ID `A+б?#` via `/servers/A%2B%D0%B1%3F%23` -> exact 200."""
    engine = create_sqlite_engine(f"sqlite:///{tmp_path / 't16.sqlite'}")
    create_schema(engine)
    repo = ServerRepository(engine)

    # Seed BOTH `A+б?#` (uppercase A) and `a+б?#` (lowercase a) to prove exact case preservation!
    target_id = "A+б?#"
    other_case_id = "a+б?#"

    for op_id, sid, ip, name, desc in (
        ("op-t16-upper", target_id, "192.0.2.160", "Верхний Регистр", "Целевая запись A+б?#"),
        ("op-t16-lower", other_case_id, "192.0.2.161", "Нижний Регистр", "Другая запись a+б?#"),
    ):
        intent = repo.create_install_intent(
            operation_id=op_id,
            session_id=f"sess-{op_id}",
            card_revision=1,
            manifest_version="v0.4-min",
            conn_ip=ip,
            conn_user="ops",
            ssh_key="-----BEGIN OPENSSH PRIVATE KEY-----\nKEY-T16\n-----END OPENSSH PRIVATE KEY-----",
            server_name=name,
            short_desc=desc,
            full_desc=f"Полное описание {sid}.",
            tags=["host", "unsupported:db"],
            tags_short_desc={
                "host": "Linux-хост",
                "unsupported:db": "Неподдерживаемая СУБД",
            },
            tags_full_desc={
                "host": "Полное описание хоста",
                "unsupported:db": "Полное описание СУБД",
            },
            inspected_on=date(2026, 12, 10),
            server_id=sid,
        )
        repo.commit_server_from_intent(intent.operation_id, intent.server_id, ready_verified=True)

    app = create_app(engine=engine, server_repo=repo)
    encoded_segment = quote(target_id, safe="")
    assert encoded_segment == "A%2B%D0%B1%3F%23"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        res = await client.get(f"/servers/{encoded_segment}")
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-store"
        assert res.json() == {
            "server_name": "Верхний Регистр",
            "ip": "192.0.2.160",
            "short_desc": "Целевая запись A+б?#",
            "tags": ["host", "unsupported:db"],
            "tags_short_desc": {
                "host": "Linux-хост",
                "unsupported:db": "Неподдерживаемая СУБД",
            },
        }

        # Verify lowercase variant resolves distinctly to the other server!
        lower_segment = quote(other_case_id, safe="")
        res_lower = await client.get(f"/servers/{lower_segment}")
        assert res_lower.status_code == 200
        assert res_lower.json()["server_name"] == "Нижний Регистр"
        assert res_lower.json()["ip"] == "192.0.2.161"

    # Also verify over a real live TCP/HTTP uvicorn server (real HTTP request-line parsing of %3F / %23!).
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
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=5.0) as tcp_client:
            tcp_res = await tcp_client.get(f"/servers/{encoded_segment}")
            assert tcp_res.status_code == 200
            assert tcp_res.headers["cache-control"] == "no-store"
            assert tcp_res.json()["server_name"] == "Верхний Регистр"
            assert tcp_res.json()["ip"] == "192.0.2.160"
    finally:
        server.should_exit = True
        await asyncio.wait_for(serve_task, timeout=5.0)
        sock.close()

    await app.state.services.session_manager.shutdown()
    engine.dispose()

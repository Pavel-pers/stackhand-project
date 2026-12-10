"""Root Agent Checkpoint 1 (CP1) — Five-Group Vertical-Slice Integration Tests.

Grounded in `docs/design_doc.md` §1–§2 (user vision):
1. An engineer opens a working chat through the real FastAPI REST API (`U-P2`).
2. First asks an architectural passport question ("На каком сервере стоит 1С и какой у него IP?")
   -> answered directly by Orchestrator (`A-03`) from SQLite short fields (`U-P1`) with ZERO SSH
   connections and ZERO delegations.
3. Then asks a live load question ("Что сейчас грузит сайт?") -> Orchestrator (`A-03` + `A-02`)
   delegates to `web-01` -> real `H-P2` AsyncSSH `HostReader.before_delegate()` + `HandleExecutor`
   executes `host.now_resources` over a real local AsyncSSH server -> Orchestrator returns a
   grounded Russian answer naming period/moment, measured CPU %, top process, and human source name
   (ZERO internal handle names like `host.now_resources`, ZERO thinking, ZERO SSH keys).
4. Engineer leaves positive feedback via `POST /sessions/{sid}/feedback`.
5. Root verifies across ALL 5 groups (`A`, `H`, `I`, `U`, `E`):
   - Canary SSH key never appears in REST responses, archive, SQLite journal, or model inputs.
   - Thinking marker never leaks into public snapshot, archive, or public SSE events.
   - `U-P3` SLI SQL (`compute_sli_report`), `export_observations_bundle` work on the real journal.
   - `E-F03` `score_format_events` confirms format metrics over the exported journal.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from pytests.handles._ssh_fixture import FixtureHost
from stackhand.agents import (
    DelegateRequest,
    SessionBudgetRegistry,
    WorkGraphDeps,
    build_work_graph,
    load_orchestrator_prompt,
)
from stackhand.app import (
    BuildIdentity,
    JournalStore,
    LangGraphSessionRunner,
    ManifestIdentity,
    ServerRepository,
    SessionManager,
    build_stand_config,
    compute_sli_report,
    create_app,
    create_schema,
    create_sqlite_engine,
    export_observations_bundle,
)
from stackhand.eval.scoring import score_format_events
from stackhand.handles import (
    HandleExecutor,
    HostRuntimeContext,
    Observation,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    ScriptedAttemptClient,
    ScriptedProvenance,
    TurnRunner,
    load_text_token_counter,
    make_scripted_tool_reply,
)


def _seed_two_servers(repo: ServerRepository, ssh_key_pem: str, canary: str) -> tuple[str, str]:
    """Commit two realistic SMB servers (`web-01`, `srv-1c`) into real SQLite via U01 intents."""
    inspected = date(2026, 12, 10)
    intent_web = repo.create_install_intent(
        operation_id="op-cp1-web-01",
        session_id="add-cp1-web-01",
        card_revision=1,
        server_id="srv-web-01",
        manifest_version="h07-v1",
        conn_ip="10.0.1.11",
        conn_user="evalbot",
        ssh_key=ssh_key_pem,
        server_name="web-01",
        short_desc="Веб-сервер сайта компании: nginx, PHP-FPM, MariaDB.",
        full_desc="Ubuntu 22.04; 2 vCPU, 4 GiB RAM; nginx + php-fpm + MariaDB.",
        tags=["host", "web"],
        tags_short_desc={"host": "Хост Ubuntu 22.04", "web": "Сайт на nginx"},
        tags_full_desc={"host": "Детали хоста web-01", "web": "Конфиг nginx /etc/nginx"},
        inspected_on=inspected,
    )
    repo.commit_server_from_intent(intent_web.operation_id, intent_web.server_id, ready_verified=True)

    intent_1c = repo.create_install_intent(
        operation_id="op-cp1-srv-1c",
        session_id="add-cp1-srv-1c",
        card_revision=1,
        server_id="srv-1c-01",
        manifest_version="h07-v1",
        conn_ip="10.0.1.12",
        conn_user="evalbot",
        ssh_key=f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary}\n-----END OPENSSH PRIVATE KEY-----\n",
        server_name="srv-1c",
        short_desc="Сервер бухгалтерии: 1С:Предприятие 8.3 и PostgreSQL 16.",
        full_desc="Ubuntu 22.04; кластер 1С 8.3 + PostgreSQL 16 + ночной pg_dump.",
        tags=["host", "unsupported:1c", "unsupported:db"],
        tags_short_desc={
            "host": "Хост Ubuntu 22.04",
            "unsupported:1c": "1С (не обслуживается)",
            "unsupported:db": "PostgreSQL (не обслуживается)",
        },
        tags_full_desc={
            "host": "Детали хоста srv-1c",
            "unsupported:1c": "Признаки кластера 1С",
            "unsupported:db": "СУБД PostgreSQL 16",
        },
        inspected_on=inspected,
    )
    repo.commit_server_from_intent(intent_1c.operation_id, intent_1c.server_id, ready_verified=True)
    return intent_web.server_id, intent_1c.server_id


async def _wait_for_session_state(
    client: httpx.AsyncClient,
    session_id: str,
    predicate: Any,
    *,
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
        await asyncio.sleep(0.03)
    raise AssertionError(f"Timed out waiting for session state; last snapshot={last!r}")


async def test_cp1_five_group_vertical_slice_passport_and_live_cpu_ssh(tmp_path: Path) -> None:
    """CP1 cross-group check: A-03 + H-P2(real AsyncSSH) + I-1..I-4 + U-P1..U-P3 + E-F03."""
    db_path = tmp_path / "cp1-stackhand.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    repo = ServerRepository(engine)
    journal = JournalStore(engine, env="eval", series_id="cp1-smoke")

    canary_secret = "CP1_CANARY_SSH_KEY_DO_NOT_LEAK_94821"
    thinking_secret_1 = "CP1_INTERNAL_THINKING_ARCH_SECRET_111"
    thinking_secret_2 = "CP1_INTERNAL_THINKING_DELEGATE_SECRET_222"
    thinking_secret_3 = "CP1_INTERNAL_THINKING_REPORT_SECRET_333"

    # Real local AsyncSSH host simulating web-01 with exact CPU delta (30.0%) & memory (75.0%)
    async with FixtureHost(allowed_user="evalbot") as web_host:
        web_host.sequential_file_bytes["/proc/stat"] = [
            b"cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 50 0 25 400 25 0 0 0 0 0\n",
            b"cpu  140 0 70 910 80 0 0 0 0 0\ncpu0 70 0 35 455 40 0 0 0 0 0\n",
        ]
        web_host.write_fixture_file(
            "/proc/meminfo",
            "MemTotal:       4000000 kB\nMemAvailable:   1000000 kB\n",
        )
        web_host.exact_commands[
            "/usr/bin/ps -eo pid=,comm=,%cpu=,%mem=,rss=,user= --sort=-%cpu --no-headers"
        ] = (
            0,
            (
                "4812 php-fpm 41.2 12.5 524288 www-data\n"
                "1024 mysqld 8.1 21.0 838860 mysql\n"
            ),
            "",
        )

        web_key_pem = web_host.user_key.export_private_key().decode("utf-8")
        web_server_id, _ = _seed_two_servers(repo, web_key_pem, canary_secret)

        # Confirm H-P2 transport fetches key ONLY via transport credentials query
        creds = repo.get_transport_credentials(web_server_id)
        assert creds.get_ssh_key() == web_key_pem

        # Prepare real H-P2 executor with real Group I GGUF token counter!
        executor = HandleExecutor()
        token_counter = load_text_token_counter(QWEN38_27B_PROFILE)
        delegate_observations: list[dict[str, Any]] = []

        async def _cp1_delegate_handler(req: DelegateRequest) -> str:
            assert req.server_name == "web-01"
            reader = web_host.make_reader()
            # Real H-P2 SSH connectivity check before launching agent
            await reader.before_delegate(timeout_s=5.0)
            # Real H-P2 host.now_resources execution over AsyncSSH
            ctx = HostRuntimeContext(
                count_tokens=token_counter,
                token_limit=2000,
                cpu_sample_interval_s=0.0,
                clock=lambda: datetime(2026, 12, 10, 6, 10, 0, tzinfo=UTC),
            )
            res = await executor.execute(
                "host.now_resources",
                {},
                reader,
                ctx,
                role="local",
                tags=("host", "web"),
            )
            assert isinstance(res, Observation), f"Unexpected handle error: {res}"
            row = res.data[0]
            assert row["cpu_pct"] == 30.0
            assert row["mem_pct"] == 75.0
            assert row["top_process"] == "php-fpm"
            wire = res.wire()
            delegate_observations.append(json.loads(wire))
            return wire

        # Real I-4 ScriptedAttemptClient + real A13 prompt + real Qwen3.8 ContextBudgetGate
        prov = ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref="cp1/vertical-slice",
            test_id="cp1/vertical-slice",
            test_hash="0" * 64,
            variant="A",
        )
        config = QWEN38_27B_PROFILE.to_model_config(seed=42)
        scripted_client = ScriptedAttemptClient(
            [
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По сохранённым описаниям серверов, 1С:Предприятие 8.3 и PostgreSQL 16 "
                            "расположены на сервере srv-1c (IP 10.0.1.12)."
                        )
                    },
                    thinking=thinking_secret_1,
                    call_id="cp1-call-arch-1",
                ),
                make_scripted_tool_reply(
                    "delegate",
                    {
                        "server-name": "web-01",
                        "prompt": "Узнай текущую загрузку CPU, памяти и топ процессов прямо сейчас.",
                    },
                    thinking=thinking_secret_2,
                    call_id="cp1-call-del-1",
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По разовой проверке ресурсов сервера web-01 на 2026-12-10 06:10 UTC: "
                            "CPU загружен на 30.0 %, память занята на 75.0 %, "
                            "наиболее нагружающий процесс — php-fpm (41.2 % CPU)."
                        )
                    },
                    thinking=thinking_secret_3,
                    call_id="cp1-call-rep-1",
                ),
            ],
            config=config,
            provenance=prov,
        )

        gate = ContextBudgetGate(QWEN38_27B_PROFILE)
        turn_runner = TurnRunner(scripted_client, gate)
        budgets = SessionBudgetRegistry()
        orch_prompt = load_orchestrator_prompt()
        work_deps = WorkGraphDeps(
            turn_runner=turn_runner,
            delegate_handler=_cp1_delegate_handler,
            instruction=orch_prompt,
            budget_registry=budgets,
            server_resolver=repo,
            env="eval",
            is_fixture=True,
            fixture_ref=prov.to_fixture_ref(),
        )
        work_graph = build_work_graph(work_deps)
        graph_runner = LangGraphSessionRunner(work_graph=work_graph)
        manager = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=graph_runner,
        )
        stand_cfg = build_stand_config(
            db_url=f"sqlite:///{db_path}",
            log_file=tmp_path / "cp1-app.jsonl",
            tracing_enabled=False,
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            session_manager=manager,
            config=stand_cfg,
        )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as api:
            # 1. Verify GET /servers exposes zero secrets
            r_list = await api.get("/servers")
            assert r_list.status_code == 200
            assert len(r_list.json()) == 2
            assert canary_secret not in r_list.text
            assert "PRIVATE KEY" not in r_list.text

            # 2. Open work session & read initial pending prompt wait_id (U03 contract)
            r_open = await api.post(
                "/sessions",
                json={"command_id": "cp1-open-1", "mode": "work"},
            )
            assert r_open.status_code == 200
            sid = r_open.json()["session_id"]
            snap0 = await _wait_for_session_state(
                api,
                sid,
                lambda s: (s.get("pending") or {}).get("kind") == "prompt",
            )
            init_wait_id = snap0["pending"]["id"]

            # 3. Ask architectural question -> direct answer, ZERO SSH connections
            r_p1 = await api.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "cp1-prompt-1",
                    "input": {
                        "kind": "prompt",
                        "wait_id": init_wait_id,
                        "text": "На каком сервере стоит 1С и какой у него IP?",
                    },
                },
            )
            assert r_p1.status_code == 200
            snap1 = await _wait_for_session_state(
                api,
                sid,
                lambda s: any(
                    ev["data"].get("kind") == "message"
                    and "10.0.1.12" in ev["data"].get("text", "")
                    for ev in s.get("events", [])
                )
                and (s.get("pending") or {}).get("kind") == "prompt",
            )
            assert len(web_host.auth_attempts) == 0, "Passport question must NOT trigger SSH"
            assert len(delegate_observations) == 0

            # 4. Follow-up live load question in same chat -> real H-P2 AsyncSSH check
            prompt_wait_id = snap1["pending"]["id"]
            r_p2 = await api.post(
                f"/sessions/{sid}/input",
                json={
                    "command_id": "cp1-prompt-2",
                    "input": {
                        "kind": "prompt",
                        "wait_id": prompt_wait_id,
                        "text": "Что сейчас грузит сайт?",
                    },
                },
            )
            assert r_p2.status_code == 200
            snap2 = await _wait_for_session_state(
                api,
                sid,
                lambda s: any(
                    ev["data"].get("kind") == "message"
                    and "php-fpm" in ev["data"].get("text", "")
                    for ev in s.get("events", [])
                )
                and (s.get("pending") or {}).get("kind") == "prompt",
            )
            assert len(web_host.auth_attempts) >= 1, "Live CPU question must reach real AsyncSSH"
            assert web_host.write_operations == [], "Read-only handle must perform ZERO writes"
            assert len(delegate_observations) == 1
            assert delegate_observations[0]["observed_at"] == "2026-12-10T06:10:00Z"

            # 5. Engineer leaves positive feedback on the live CPU reply
            cpu_msg = next(
                ev["data"]
                for ev in snap2["events"]
                if ev["data"].get("kind") == "message" and "php-fpm" in ev["data"]["text"]
            )
            assert "host.now_resources" not in cpu_msg["text"]
            r_fb = await api.post(
                f"/sessions/{sid}/feedback",
                json={
                    "command_id": "cp1-fb-1",
                    "message_id": cpu_msg["message_id"],
                    "rating": "up",
                    "comment": "Точно и без захода по SSH",
                },
            )
            assert r_fb.status_code == 200

            # 6. Verify ZERO secret & thinking leakage across public HTTP snapshots
            public_dump = json.dumps([snap1, snap2], ensure_ascii=False)
            for forbidden in (
                canary_secret,
                web_key_pem,
                thinking_secret_1,
                thinking_secret_2,
                thinking_secret_3,
            ):
                assert forbidden not in public_dump

        # 7. Verify ScriptedAttemptClient consumed exact queue with zero secret leakage in prompts
        scripted_client.assert_complete()
        assert len(scripted_client.snapshots) == 3
        for shot in scripted_client.snapshots:
            raw_body = shot.prepared.body.decode("utf-8")
            assert canary_secret not in raw_body
            assert "PRIVATE KEY" not in raw_body

        # 8. Verify U-P3 pre-cleanup export + SLI SQL + E-F03 format scorer over real journal
        manifest = ManifestIdentity(
            run_id="cp1-vertical-slice",
            test_id="cp1/vertical-slice",
            test_hash="0" * 64,
            variant="A",
            repeat=1,
            mode="e2e",
            build=BuildIdentity(
                ollama_version="0.40.21",
                model_name=QWEN38_27B_PROFILE.model_tag,
                model_digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
                modelfile_hash=QWEN38_27B_PROFILE.modelfile_sha256(),
                prompt_hashes={"orchestrator": orch_prompt.version_hash},
                dataset_version="0.5",
                dataset_hash="0" * 64,
            ),
        )
        bundle = export_observations_bundle(
            journal,
            scope_keys=[("session", sid)],
            manifest=manifest,
        )
        assert bundle.is_complete
        session_events = bundle.events_for_scope("session", sid)
        bundle_json = json.dumps(
            [
                {
                    "seq": ev.seq,
                    "kind": ev.kind,
                    "role": ev.role,
                    "payload": ev.payload,
                }
                for ev in session_events
            ],
            ensure_ascii=False,
        )
        assert canary_secret not in bundle_json
        assert "PRIVATE KEY" not in bundle_json
        assert thinking_secret_2 in bundle_json  # technical journal preserves thinking!

        sli = compute_sli_report(
            engine,
            env="eval",
            from_utc="2026-12-09T00:00:00.000000Z",
            to_utc="2026-12-11T00:00:00.000000Z",
            series_id="cp1-smoke",
        )
        assert sli.dislikes == 0

        # Fixture calls stay isolated in scripted_records (never pollute candidate shares per E12!)
        fmt_report = score_format_events(session_events)
        assert len(fmt_report.candidate_records) == 0
        assert len(fmt_report.scripted_records) == 3
        assert all(rec.fmt_json and rec.fmt_schema for rec in fmt_report.scripted_records)

    engine.dispose()

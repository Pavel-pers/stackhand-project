"""Checkpoint 2 (CP2) Full-Stack 5-Group Integration Test (Both User Paths + Delete).

Exercises the complete assembled Stackhand product across ALL 5 groups with ZERO
mocked cross-group boundaries:
  - Group U (`U-P1..U-P6`): FastAPI REST/SSE, SQLite `ServerRepository` & `JournalStore`,
    `H04PreflightChecker`, `H04RightsRechecker`, `InstallCommitCoordinator` / `A12`,
    `ServerDeletionService`, `export_observations_bundle`, built `frontend/dist` SPA.
  - Group A (`A-01..A-06`): `build_add_graph` (inspector + curator + card revision +
    `install_toolkit` -> `save_server`), `build_work_graph` + per-invocation `local_agent`.
  - Group H (`H-P1..H-P6`): real AsyncSSH/SFTP `Connection`/`HostReader`, real `insp.*`,
    real `H-P5` Type-A history (`host.volumes_usage`) & Type-B (`host.now_resources`),
    real `H-P6` `SystemToolkitInstaller` (`H13`) & `SystemServerRemover` (`H14`).
  - Group I (`I-1..I-5`): `TurnRunner`, `ContextBudgetGate`, `SessionCallBudget`,
    `ScriptedAttemptClient` (`I06`), `QWEN38_27B_PROFILE` (`load_text_token_counter`).
  - Group E (`E-F01..E-F05`): `assert_no_secrets` across exported replay bundle & API/SSE.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from pytests.handles._lifecycle_fixture import (
    TEST_INSTALL_POLICIES,
    TEST_INSTALLER_PATH,
    LifecycleFixtureHost,
)
from stackhand.agents import (
    AddGraphDeps,
    WorkGraphDeps,
    build_add_graph,
    build_work_graph,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
)
from stackhand.app import (
    BuildIdentity,
    H04PreflightChecker,
    H04RightsRechecker,
    JournalStore,
    LangGraphSessionRunner,
    ManifestIdentity,
    ServerRepository,
    create_app,
    create_schema,
    create_sqlite_engine,
    export_observations_bundle,
)
from stackhand.eval.probe_host import assert_no_secrets
from stackhand.handles import (
    HandleExecutor,
    HostObservationProfile,
    HostRuntimeContext,
    SystemServerRemover,
    SystemToolkitInstaller,
    build_toolkit_manifest,
    manifest_to_install_spec,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    ScriptedAttemptClient,
    TurnRunner,
    make_scripted_tool_reply,
)


def _write_host_file(host: LifecycleFixtureHost, path: str, text: str) -> None:
    target = host.root / path.lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def _write_host_snapshot_files(host: LifecycleFixtureHost) -> None:
    """Seed realistic Linux `/proc` & command outputs for real `insp.*` & `host.now_resources`."""
    host.exact_commands["/usr/bin/uname -srmo"] = (
        0,
        "Linux 5.15.0-204-generic x86_64 GNU/Linux\n",
        "",
    )
    host.exact_commands["/usr/bin/hostnamectl --static"] = (0, "cp2-office-01\n", "")
    host.exact_commands["/usr/bin/nproc"] = (0, "2\n", "")
    host.exact_commands["/usr/bin/df -B1 -P -T"] = (
        0,
        (
            "Filesystem     Type  1B-blocks      Used   Available Capacity Mounted on\n"
            "/dev/vda1      ext4 50000000000 36000000000 14000000000      72% /\n"
        ),
        "",
    )
    host.exact_commands["/usr/bin/df -P -i"] = (
        0,
        (
            "Filesystem      Inodes  IUsed   IFree IUse% Mounted on\n"
            "/dev/vda1      3200000 240000 2960000    8% /\n"
        ),
        "",
    )
    host.exact_commands["/usr/bin/lsblk -J -b -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT"] = (
        0,
        json.dumps(
            {
                "blockdevices": [
                    {
                        "name": "vda",
                        "size": 53687091200,
                        "type": "disk",
                        "fstype": None,
                        "mountpoint": None,
                        "children": [
                            {
                                "name": "vda1",
                                "size": 50000000000,
                                "type": "part",
                                "fstype": "ext4",
                                "mountpoint": "/",
                            }
                        ],
                    }
                ]
            }
        ),
        "",
    )
    _write_host_file(
        host,
        "/etc/os-release",
        'NAME="Ubuntu"\nVERSION="22.04.5 LTS (Jammy Jellyfish)"\nID=ubuntu\nVERSION_ID="22.04"\n',
    )
    _write_host_file(
        host,
        "/proc/meminfo",
        (
            "MemTotal:        4194304 kB\n"
            "MemFree:         1048576 kB\n"
            "MemAvailable:    2097152 kB\n"
            "Buffers:          131072 kB\n"
            "Cached:           917504 kB\n"
            "SwapTotal:       1048576 kB\n"
            "SwapFree:        1048576 kB\n"
        ),
    )
    _write_host_file(host, "/proc/loadavg", "0.42 0.38 0.31 1/180 2025\n")
    _write_host_file(host, "/proc/uptime", "864000.00 1720000.00\n")
    host.sequential_file_bytes["/proc/stat"] = [
        b"cpu  1000 0 500 8500 100 0 0 0 0 0\n",
        b"cpu  1250 0 600 9150 100 0 0 0 0 0\n",
    ]


async def _wait_for_session_state(
    client: httpx.AsyncClient,
    session_id: str,
    predicate: Any,
    *,
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout_s
    last: dict[str, Any] = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/sessions/{session_id}")
        assert resp.status_code == 200, resp.text
        last = resp.json()
        if predicate(last):
            return last
        await asyncio.sleep(0.05)
    raise AssertionError(f"Timed out waiting for session {session_id}; last state: {last}")


@pytest.mark.asyncio
async def test_cp2_full_two_paths_add_install_work_history_and_delete(tmp_path: Path) -> None:
    """End-to-end CP2 proof across ALL 5 groups (A + H + I + U + E) with real AsyncSSH & SQLite."""
    host = LifecycleFixtureHost(allowed_user="deployer")
    host.enable_default_telegraf_records()
    _write_host_snapshot_files(host)

    await host.start()
    try:
        listen_host = "127.0.0.1"
        port = host.port
        kh_path = host.known_hosts_path
        private_key_pem = host.user_key.export_private_key().decode("utf-8")

        db_path = tmp_path / "cp2.sqlite3"
        engine = create_sqlite_engine(f"sqlite:///{db_path}")
        create_schema(engine)
        servers = ServerRepository(engine)
        journal = JournalStore(engine, env="eval")

        # Real Group I tokenizer & budget gate for Qwen3.8-27B
        budget_gate = ContextBudgetGate(QWEN38_27B_PROFILE)
        model_cfg = QWEN38_27B_PROFILE.to_model_config(seed=42)

        # Deterministic scripted model turns covering:
        # 1. Add path: inspector (`insp.host_info` -> `insp.volumes` -> `submit`) ->
        #    curator (`confirmation` rev 1 -> remark -> `confirmation` rev 2) -> confirm ->
        #    real `H13` `SystemToolkitInstaller` + `U09` atomic SQLite commit!
        # 2. Work path: orchestrator (`delegate`) -> local_agent (`host.volumes_usage` [Type-A] ->
        #    `host.now_resources` [Type-B] -> `answer`) -> orchestrator (`answer-user`).
        steps = [
            # --- Add Path: Inspector ---
            make_scripted_tool_reply("insp.hardware", {}, call_id="cp2-insp-1"),
            make_scripted_tool_reply("insp.volumes", {}, call_id="cp2-insp-2"),
            make_scripted_tool_reply(
                "submit",
                {
                    "full-desc": (
                        "Офисный сервер cp2-office-01 на Ubuntu 22.04.5 LTS, 2 vCPU, "
                        "4 ГБ ОЗУ, диск 50 ГБ занят на 72 %."
                    ),
                    "tags": ["host"],
                    "tags-full-desc": {
                        "host": "Ubuntu 22.04.5 LTS, 2 vCPU, 4 ГБ ОЗУ, корень /dev/vda1 50 ГБ."
                    },
                },
                call_id="cp2-insp-submit",
            ),
            # --- Add Path: Curator rev 1 ---
            make_scripted_tool_reply(
                "confirmation",
                {
                    "server-name": "Офисный сервер",
                    "short-desc": "Офисный Linux-сервер общего назначения на Ubuntu 22.04.",
                    "tags-short-desc": {"host": "Ubuntu 22.04, 2 vCPU, 4 ГБ ОЗУ, диск 50 ГБ."},
                },
                call_id="cp2-cur-rev1",
            ),
            # --- Add Path: Curator rev 2 after engineer remark ---
            make_scripted_tool_reply(
                "confirmation",
                {
                    "server-name": "Офис Главный",
                    "short-desc": "Главный офисный Linux-сервер на Ubuntu 22.04.",
                    "tags-short-desc": {"host": "Ubuntu 22.04, 2 vCPU, 4 ГБ ОЗУ, диск 50 ГБ."},
                },
                call_id="cp2-cur-rev2",
            ),
            # --- Work Path: Orchestrator delegates -> Local Agent executes Type-A & Type-B ---
            make_scripted_tool_reply(
                "delegate",
                {
                    "server-name": "Офис Главный",
                    "prompt": (
                        "Проверь историю заполнения корневого диска и текущую загрузку "
                        "ресурсов. Период start=2025-10-08T00:00:00+00:00, "
                        "end=2025-10-10T00:00:00+00:00."
                    ),
                },
                call_id="cp2-orch-del",
            ),
            make_scripted_tool_reply(
                "host.volumes_usage",
                {
                    "window": {
                        "start": "2025-10-08T00:00:00+00:00",
                        "end": "2025-10-10T00:00:00+00:00",
                    },
                },
                call_id="cp2-la-vol",
            ),
            make_scripted_tool_reply("host.now_resources", {}, call_id="cp2-la-now"),
            make_scripted_tool_reply(
                "answer",
                {
                    "text": (
                        "По журналу дисковых измерений за 2025-10-08 00:00 UTC — "
                        "2025-10-10 00:00 UTC корневой том / вырос с 70 % до 72 %, "
                        "а по разовой проверке ресурсов сейчас CPU 25 %, свободно 2 ГБ ОЗУ."
                    )
                },
                call_id="cp2-la-ans",
            ),
            make_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "На сервере «Офис Главный» за период с 2025-10-08 00:00 UTC по "
                        "2025-10-10 00:00 UTC по журналу дисков занятость тома / выросла "
                        "с 70 % до 72 %; по разовой проверке ресурсов сейчас загрузка "
                        "CPU около 25 %, свободно 2 ГБ памяти."
                    )
                },
                call_id="cp2-orch-ans",
            ),
        ]
        scripted_client = ScriptedAttemptClient(steps=steps, config=model_cfg)
        turn_runner = TurnRunner(attempt_client=scripted_client, context_gate=budget_gate)

        # Real H-P6 SystemToolkitInstaller & SystemServerRemover targeting embedded AsyncSSH host
        installer = SystemToolkitInstaller(
            known_hosts=str(kh_path),
            port=port,
            install_policies=TEST_INSTALL_POLICIES,
            installer_path=TEST_INSTALLER_PATH,
            poll_interval_s=0.05,
            retry_delay_s=0.01,
        )
        remover = SystemServerRemover(
            known_hosts=str(kh_path),
            port=port,
            installer_path=TEST_INSTALLER_PATH,
            retry_delay_s=0.01,
        )
        preflight = H04PreflightChecker(
            known_hosts=str(kh_path),
            port=port,
            policies=TEST_INSTALL_POLICIES,
            retry_delay_s=0.01,
        )
        rights_rechecker = H04RightsRechecker(
            known_hosts=str(kh_path),
            port=port,
            policies=TEST_INSTALL_POLICIES,
            retry_delay_s=0.01,
        )
        executor = HandleExecutor()  # ALL 36/36 real handles (`H-P5`)!

        # Fixed clock inside window [2025-10-08T00:00:00Z, 2025-10-10T00:00:00Z)
        fixed_now = datetime(2025, 10, 10, 0, 5, 0, tzinfo=UTC)
        host.now_epoch = fixed_now.timestamp() - 3600.0

        add_deps = AddGraphDeps(
            turn_runner=turn_runner,
            inspector_instruction=load_inspector_prompt(),
            curator_instruction=load_curator_prompt(),
            server_repo=servers,
            journal=journal,
            handle_executor=executor,
            install_policies=TEST_INSTALL_POLICIES,
            installer=installer,
            rights_rechecker=rights_rechecker,
            manifest_version="1",
            manifest_spec_factory=lambda consent: manifest_to_install_spec(
                build_toolkit_manifest(
                    HostObservationProfile(tags=tuple(consent.supported_manifest_tags))
                )
            ),
            known_hosts=str(kh_path),
            ssh_port=port,
            ssh_retry_delay_s=0.01,
            inspected_on_factory=lambda: date(2025, 10, 10),
            env="eval",
        )
        work_deps = WorkGraphDeps(
            turn_runner=turn_runner,
            instruction=load_orchestrator_prompt(),
            local_agent_instruction=load_local_agent_prompt(),
            server_repo=servers,
            journal=journal,
            handle_executor=executor,
            known_hosts=str(kh_path),
            ssh_port=port,
            ssh_retry_delay_s=0.01,
            host_runtime_context_factory=lambda _target: HostRuntimeContext(
                clock=lambda: fixed_now,
                log_dir="/var/log/stackhand",
            ),
            env="eval",
        )

        runner = LangGraphSessionRunner(
            work_graph=build_work_graph(work_deps),
            add_graph=build_add_graph(add_deps),
            checkpointer=InMemorySaver(),
        )
        app = create_app(
            engine=engine,
            server_repo=servers,
            journal=journal,
            runner=runner,
            preflight_checker=preflight,
            installer=installer,
            server_remover=remover,
            env="eval",
            static_dir=Path("frontend/dist"),
        )

        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://cp2.test") as client:
                # 0. Built React SPA is served cleanly
                spa_resp = await client.get("/")
                assert spa_resp.status_code == 200
                assert "<!doctype html>" in spa_resp.text.lower()

                # === PATH 1: Add Server (Preflight -> Inspect -> Card Rev1 -> Remark -> Rev2 -> Confirm -> Real H13 Install -> Commit) ===
                pf_resp = await client.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": listen_host,
                        "conn-user": "deployer",
                        "conn-ssh-key": private_key_pem,
                        "description": "Офисный сервер cp2-office-01 для общих задач",
                    },
                )
                assert pf_resp.status_code == 200, pf_resp.text
                pf_data = pf_resp.json()
                assert pf_data["admission_id"]
                admission_id = pf_data["admission_id"]

                add_open = await client.post(
                    "/sessions",
                    json={
                        "mode": "add",
                        "command_id": "cp2-open-add-1",
                        "admission_id": admission_id,
                    },
                )
                assert add_open.status_code in (200, 201), add_open.text
                add_sid = add_open.json()["session_id"]

                # Wait for Card Revision 1
                rev1 = await _wait_for_session_state(
                    client,
                    add_sid,
                    lambda s: s.get("pending") and s["pending"]["kind"] == "card",
                )
                card_events_1 = [
                    ev["data"] for ev in rev1["events"] if ev.get("data", {}).get("kind") == "card"
                ]
                assert card_events_1 and card_events_1[-1]["server_name"] == "Офисный сервер"
                assert card_events_1[-1]["revision"] == 1
                assert private_key_pem not in json.dumps(rev1)

                # Send engineer remark renaming server -> wait for Card Revision 2
                remark_resp = await client.post(
                    f"/sessions/{add_sid}/input",
                    json={
                        "command_id": "cp2-cmd-remark-1",
                        "input": {
                            "kind": "remark",
                            "wait_id": rev1["pending"]["id"],
                            "text": "Назовите сервер «Офис Главный»",
                        },
                    },
                )
                assert remark_resp.status_code in (200, 202), remark_resp.text
                rev2 = await _wait_for_session_state(
                    client,
                    add_sid,
                    lambda s: (
                        s.get("pending")
                        and s["pending"]["kind"] == "card"
                        and len(
                            [ev for ev in s["events"] if ev.get("data", {}).get("kind") == "card"]
                        )
                        >= 2
                    ),
                )
                card_events_2 = [
                    ev["data"] for ev in rev2["events"] if ev.get("data", {}).get("kind") == "card"
                ]
                assert card_events_2[-1]["revision"] == 2
                assert card_events_2[-1]["server_name"] == "Офис Главный"

                # Confirm card -> triggers REAL H13 SystemToolkitInstaller + REAL U09 SQLite commit!
                confirm_resp = await client.post(
                    f"/sessions/{add_sid}/input",
                    json={
                        "command_id": "cp2-cmd-confirm-1",
                        "input": {
                            "kind": "confirm",
                            "wait_id": rev2["pending"]["id"],
                        },
                    },
                )
                assert confirm_resp.status_code in (200, 202), confirm_resp.text
                add_done = await _wait_for_session_state(
                    client, add_sid, lambda s: s.get("closed") is not None
                )
                assert add_done["closed"]["reason"] == "added"
                assert host.telegraf_active is True
                assert any(r.get("command") == "install" for r in host.installer_requests)

                # Verify SQLite server record & read-only detail endpoint (ZERO SSH key!)
                srv_payload = (await client.get("/servers")).json()
                srv_list = srv_payload if isinstance(srv_payload, list) else srv_payload["items"]
                assert len(srv_list) == 1
                server_id = srv_list[0]["server_id"]
                assert srv_list[0]["server_name"] == "Офис Главный"
                detail = (await client.get(f"/servers/{server_id}")).json()
                assert detail["tags"] == ["host"]
                assert "ssh_key" not in json.dumps(detail)
                assert private_key_pem not in json.dumps(detail)

                # === PATH 2: Working Chat (Real Type-A History + Real Type-B One-Shot via H-P5) ===
                # Seed 2 days of canonical `volumes` JSONL observations into `/var/log/stackhand/volumes.jsonl`
                vol_path = host.root / "var/log/stackhand/volumes.jsonl"
                vol_path.parent.mkdir(parents=True, exist_ok=True)
                t0 = datetime(2025, 10, 8, 0, 0, 0, tzinfo=UTC)
                vol_lines: list[str] = []
                for step_idx in range(49):  # hourly across 48h -> 70% to 72%
                    ts_point = int((t0 + timedelta(hours=step_idx)).timestamp())
                    used_pct = 70.0 + (2.0 * step_idx / 48.0)
                    used_bytes = int(50_000_000_000 * used_pct / 100.0)
                    vol_lines.append(
                        json.dumps(
                            {
                                "name": "disk",
                                "tags": {
                                    "device": "vda1",
                                    "path": "/",
                                    "kind": "metric",
                                    "src": "volumes",
                                    "v": "1",
                                },
                                "fields": {
                                    "total": 50_000_000_000,
                                    "used": used_bytes,
                                    "free": 50_000_000_000 - used_bytes,
                                    "used_percent": round(used_pct, 3),
                                },
                                "timestamp": ts_point,
                            }
                        )
                    )
                vol_path.write_text("\n".join(vol_lines) + "\n", encoding="utf-8")

                work_open = await client.post(
                    "/sessions",
                    json={"mode": "work", "command_id": "cp2-open-work-1"},
                )
                assert work_open.status_code in (200, 201), work_open.text
                work_sid = work_open.json()["session_id"]
                work_wait = await _wait_for_session_state(
                    client, work_sid, lambda s: s.get("pending") is not None
                )
                prompt_resp = await client.post(
                    f"/sessions/{work_sid}/input",
                    json={
                        "command_id": "cp2-cmd-work-1",
                        "input": {
                            "kind": "prompt",
                            "wait_id": work_wait["pending"]["id"],
                            "text": "Как менялся корневой диск на Офис Главный за последние 2 дня и какая сейчас нагрузка?",
                        },
                    },
                )
                assert prompt_resp.status_code in (200, 202), prompt_resp.text
                work_done = await _wait_for_session_state(
                    client,
                    work_sid,
                    lambda s: any(
                        ev.get("data", {}).get("kind") == "message"
                        and ev["data"].get("speaker") == "assistant"
                        for ev in s.get("events", [])
                    ),
                )
                assert work_done["pending"] is not None
                assert work_done["pending"]["kind"] == "prompt"
                answer_msgs = [
                    ev["data"]
                    for ev in work_done["events"]
                    if ev.get("data", {}).get("kind") == "message"
                    and ev["data"].get("speaker") == "assistant"
                ]
                assert answer_msgs
                final_msg = answer_msgs[-1]
                assert "70 %" in final_msg["text"] and "72 %" in final_msg["text"]
                assert "host.volumes_usage" not in final_msg["text"]
                assert "host.now_resources" not in final_msg["text"]

                # Submit positive feedback on the final assistant answer
                fb_resp = await client.post(
                    f"/sessions/{work_sid}/feedback",
                    json={
                        "command_id": "cp2-cmd-fb-1",
                        "message_id": final_msg["message_id"],
                        "rating": "up",
                    },
                )
                assert fb_resp.status_code in (200, 201), fb_resp.text

                # Close working session cleanly via Stop so observations bundle is complete
                stop_resp = await client.post(
                    f"/sessions/{work_sid}/input",
                    json={"command_id": "cp2-cmd-stop-1", "input": {"kind": "stop"}},
                )
                assert stop_resp.status_code in (200, 202), stop_resp.text
                work_closed = await _wait_for_session_state(
                    client, work_sid, lambda s: s.get("closed") is not None
                )
                assert work_closed["closed"]["reason"] == "stopped"

                # Verify real Type-A & Type-B handles executed with `is_fixture=False` in SQLite journal!
                bundle = export_observations_bundle(
                    journal,
                    scope_keys=[("session", work_sid)],
                    manifest=ManifestIdentity(
                        run_id="cp2-fullstack-check",
                        test_id="cp2/fullstack-two-paths",
                        test_hash="0" * 64,
                        variant="A",
                        repeat=1,
                        mode="e2e",
                        build=BuildIdentity(
                            ollama_version="0.40.21",
                            model_name=QWEN38_27B_PROFILE.model_tag,
                            model_digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
                            modelfile_hash=QWEN38_27B_PROFILE.modelfile_sha256(),
                            prompt_hashes={
                                "orchestrator": load_orchestrator_prompt().version_hash,
                                "local_agent": load_local_agent_prompt().version_hash,
                                "inspector": load_inspector_prompt().version_hash,
                                "curator": load_curator_prompt().version_hash,
                            },
                            dataset_version="0.5",
                            dataset_hash="0" * 64,
                        ),
                    ),
                )
                assert bundle.is_complete is True
                work_events = bundle.events_for_scope("session", work_sid)
                assert_no_secrets(
                    [ev.payload for ev in work_events], context="cp2_work_bundle"
                )
                tool_names = [
                    ev.payload["name"]
                    for ev in work_events
                    if ev.kind == "tool.finished"
                ]
                assert "host.volumes_usage" in tool_names
                assert "host.now_resources" in tool_names
                for ev in work_events:
                    if ev.kind == "tool.finished" and ev.payload["name"] in {
                        "host.volumes_usage",
                        "host.now_resources",
                    }:
                        assert ev.is_fixture is False
                        assert ev.payload["outcome"] == "ok"

                # === PATH 3: Delete Server (Real H14 SystemServerRemover + U10 ServerDeletionService -> IP Freed) ===
                del_resp = await client.delete(f"/servers/{server_id}")
                assert del_resp.status_code == 200, del_resp.text
                del_body = del_resp.json()
                assert del_body["server_id"] == server_id
                assert del_body["cleanup_outcome"] == "cleaned"
                assert host.telegraf_active is False
                assert any(r.get("command") == "uninstall" for r in host.installer_requests)
                assert (await client.get(f"/servers/{server_id}")).status_code == 404

                # Canonical IP is immediately freed for a fresh preflight!
                pf_again = await client.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": listen_host,
                        "conn-user": "deployer",
                        "conn-ssh-key": private_key_pem,
                        "description": "Повторное добавление cp2-office-01",
                    },
                )
                assert pf_again.status_code == 200
                assert pf_again.json()["admission_id"]

                # Confirm every scripted step was consumed cleanly with zero leftovers
                scripted_client.assert_complete()
        finally:
            engine.dispose()
    finally:
        await host.close()

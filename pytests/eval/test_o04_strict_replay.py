"""Wave ``E-F15`` offline verification suite: ``O-01-T09``, ``O-02-T13``, ``O-03-T05``, strict v2 pre-reset bundle export, and ALL 11 ``O-04-T01..T11`` checks.

Strictly CPU-only / offline:
- ZERO live SSH, ZERO live L40 Ollama, ZERO live Phoenix network calls, ZERO live ``codex exec``.
- ZERO local developer home-directory paths, ZERO real DO/GPU public IPs, ZERO secrets or private keys.
- All ``O-04`` replay checks execute under ``ReplayIsolationGuard`` + ``pytest-httpx`` (``httpx_mock``)
  + ``pytest-socket`` (``disable_socket(allow_unix_socket=True)``).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import socket
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import pytest_socket
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from pytest_httpx import HTTPXMock
from sqlalchemy import text
from sqlalchemy.orm import Session

from pytests.eval.conftest import aresolve_maybe_awaitable
from stackhand.agents import (
    AddGraphDeps,
    HandleExecutionOutput,
    HandleReplayCallContext,
    LocalAgentQuotas,
    LocalAgentRunState,
    OrchestratorQuotas,
    ReplaySentinelCredentials,
    WorkGraphDeps,
    WorkGraphState,
    compile_add_graph,
    compile_work_graph,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
    make_replay_sequence_factory,
    project_local_agent_server,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.graph_adapter import InstallReceipt
from stackhand.app.install import (
    CompensationReceipt,
    InstallManifestSpec,
    RequiredSourceSpec,
    RightsRecheckResult,
)
from stackhand.app.journal import (
    JournalStore,
    ModelDispatchValidationRow,
    RequestRecordRow,
    assert_no_secrets,
)
from stackhand.app.servers import ServerRepository
from stackhand.eval.baseline_cycle import (
    DEFAULT_STAND_REPORTS_DIR,
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    BaselineExecutionItem,
    StaticFakeGpuSampler,
    _atomic_write_json,
    build_node_isolate_executor,
    export_first_pass_manual_verification_ledger,
    load_forbidden_public_ip_map,
    upsert_bundle_anchors,
)
from stackhand.eval.baseline_executors import StandExecutionConfig
from stackhand.eval.cli import main as eval_cli_main
from stackhand.eval.package import LoadedPackage, LoadedVariant
from stackhand.eval.replay import (
    StrictReplayHostReader,
    StrictReplayInstaller,
    StrictReplayRightsRechecker,
    areplay_trace_strict,
    export_strict_v2_replay_bundle_from_journal,
)
from stackhand.eval.runner import (
    PermissiveContextGate,
    build_scripted_tool_reply,
    run_node_isolate_variant,
    run_system_i06_scenario,
)
from stackhand.eval.strict_replay import _make_model_config_from_manifest
from stackhand.eval.system_suite import _make_sqlite_env
from stackhand.handles import (
    HandleError,
    Observation,
    TransportFailure,
    Window,
)
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetResult,
    Failure,
    ModelConfig,
    NotSent,
    PreparedRequest,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStep,
    SessionCallBudget,
    TurnRunner,
    make_scripted_raw_reply,
    make_scripted_tool_reply,
)
from stackhand.inference.profiles import RunBuildIdentity
from stackhand.observability.replay_bundle import (
    INVENTORY_FILENAME,
    STRICT_BUNDLE_REQUIRED_FILES,
    BundleRegistryAnchor,
    ClientBundleExportForbiddenError,
    ExternalBoundaryViolationError,
    ReplayIsolationGuard,
    compute_bundle_directory_digest,
    load_and_verify_replay_bundle,
    verify_bundle_immutability,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = REPO_ROOT / "stackhand" / "agents" / "prompts"


# ---------------------------------------------------------------------------
# Shared Offline Builders & Helpers
# ---------------------------------------------------------------------------


def _utc_series(start: datetime, count: int = 80, step_s: int = 5) -> list[datetime]:
    return [start + timedelta(seconds=i * step_s) for i in range(count)]


def _make_scripted_client(
    steps: Sequence[Any],
    *,
    seed: int = 42,
    fixture_ref: str = "o04-test",
) -> ScriptedAttemptClient:
    return ScriptedAttemptClient(
        list(steps),
        config=QWEN38_27B_PROFILE.to_model_config(seed=seed),
        provenance=ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref=fixture_ref,
            test_id=fixture_ref,
            variant="A",
        ),
    )


def _sample_servers_wire() -> list[dict[str, Any]]:
    return [
        {
            "server-name": "web-01",
            "ip": "192.0.2.10",
            "user": "evalbot",
            "short-desc": "Веб-сервер приложения",
            "tags": ["host", "web"],
            "tags-short-desc": {"host": "Ubuntu 24.04", "web": "Nginx reverse proxy"},
        }
    ]


def _sample_local_projection() -> dict[str, Any]:
    return {
        "server-name": "web-01",
        "ip": "192.0.2.10",
        "user": "evalbot",
        "full-desc": "Основной веб-сервер web-01.",
        "tags": ["host", "web"],
        "tags-full-desc": {"host": "Ubuntu 24.04 LTS, 4 vCPU", "web": "Nginx 1.24"},
    }


def _recompute_local_inventory(bundle_dir: Path) -> str:
    """Recompute local ``bundle_inventory.json`` checksums after tampering a file in a copy."""
    inv_path = bundle_dir / INVENTORY_FILENAME
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    files_list: list[dict[str, Any]] = []
    for fname in sorted(STRICT_BUNDLE_REQUIRED_FILES):
        fpath = bundle_dir / fname
        if fpath.is_file():
            raw = fpath.read_bytes()
            files_list.append(
                {
                    "path": fname,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "size_bytes": len(raw),
                }
            )
    inv["files"] = files_list
    inv_bytes = (json.dumps(inv, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    inv_path.write_bytes(inv_bytes)
    return hashlib.sha256(inv_bytes).hexdigest()


def _make_manifest_extra(
    *,
    prompt_hashes: Mapping[str, str] | None = None,
    seed: int = 42,
) -> dict[str, Any]:
    return {
        "graph_revision": "test-rev-o04",
        "dataset_version": "0.5",
        "dataset_hash": "a" * 64,
        "model_name": "qwen38-27b",
        "model_tag": QWEN38_27B_PROFILE.model_tag,
        "model_hash": "sha256:" + "b" * 64,
        "ollama_version": "0.40.21",
        "modelfile_hash": "c" * 64,
        "sampling_params": {
            "seed": seed,
            "temperature": QWEN38_27B_PROFILE.temperature,
            "top_p": QWEN38_27B_PROFILE.top_p,
            "top_k": QWEN38_27B_PROFILE.top_k,
            "num_ctx": QWEN38_27B_PROFILE.num_ctx,
            "num_predict": QWEN38_27B_PROFILE.num_predict,
            "think": QWEN38_27B_PROFILE.think,
            "truncate": QWEN38_27B_PROFILE.truncate,
        },
        "prompt_hashes": dict(
            prompt_hashes
            or {
                "orchestrator": "1" * 64,
                "local": "2" * 64,
                "inspector": "3" * 64,
                "curator": "4" * 64,
            }
        ),
        "stand_image_ids": {"work-01": "sha256:" + "e" * 64},
        "judge_version": "codex-cli-0.42.0",
        "judge_rubric_hashes": {"judge-orch-report": "9" * 64},
    }


def _make_ni_local_package(
    *,
    test_id: str = "main/node-isolate/local/test-o01",
    pre_tool_calls: Sequence[Mapping[str, Any]] = (),
    handle_fixtures: Mapping[str, Any] | None = None,
) -> tuple[LoadedPackage, LoadedVariant]:
    inp: dict[str, Any] = {
        "server_name": "srv-1c",
        "tags": ["host"],
        "server": {
            "server-name": "srv-1c",
            "ip": "192.0.2.15",
            "user": "evalbot",
            "full-desc": "Сервер 1С",
            "tags": ["host"],
            "tags-full-desc": {"host": "Ubuntu 24.04"},
        },
        "quotas": {"read": 20},
        "task": "Проверь размер каталога /var/log.",
        "now": "2026-10-27T10:00:00+03:00",
        "tool_calls": list(pre_tool_calls),
    }
    if handle_fixtures is not None:
        inp["handle_fixtures"] = dict(handle_fixtures)
    pkg = LoadedPackage(
        test_id=test_id,
        requested_test_id=test_id,
        leaf_dir=REPO_ROOT,
        kind="node-isolate",
        role="local",
        codes=(),
        step=None,
        chain_path=None,
        variants={},
        computed_test_hash=None,
        expected_test_hash=None,
        executable=True,
    )
    lv = LoadedVariant(
        variant="A",
        portion="minimum",
        exclude_reason=None,
        executable=True,
        input_path="input.json",
        input_data=inp,
        expected_raw=None,
        expected_action=None,
        metrics={},
    )
    return pkg, lv


async def _record_two_request_work_chat_bundle(
    tmp_path: Path,
    *,
    private_canary: str | None = None,
) -> tuple[Path, str, str, str, str]:
    """Produce a real 2-request work chat SQLite DB, export strict v2 bundle, and DELETE SQLite."""
    db_path = tmp_path / "stand_t01.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval", series_id="o04-t01-series")
    session_id = "sess-o04-t01"
    clock = make_replay_sequence_factory(
        _utc_series(datetime(2026, 4, 10, 9, 0, 0, tzinfo=UTC), 120),
        label="t01_clock",
    )
    journal.open_session(session_id, mode="work", ts=clock(), clock_source="scenario_clock", env="eval")

    obs_q1 = Observation(
        observed_at="2026-04-10T09:00:00Z",
        data=[{"cpu_pct": 14.2, "mem_pct": 41.0}],
    )
    obs_q2 = Observation(
        period=Window(start="2026-04-10T08:00:00Z", end="2026-04-10T09:05:00Z"),
        data=[{"mount": "/var/lib/postgresql", "used_pct": 81.0}],
        warnings=["partial_window_warning"],
        truncated=True,
    )

    q_steps = [
        # Q1: delegate -> host.now_resources -> answer -> answer-user
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "delegate",
                {"server-name": "web-01", "prompt": "Проверь CPU сейчас."},
                call_id="q1-del-1",
            )
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply("host.now_resources", {}, call_id="q1-read-1")
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply("answer", {"text": "CPU 14.2%, память 41%."}, call_id="q1-ans-1")
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "answer-user",
                {"text": "Первый ответ по web-01: CPU 14.2%."},
                call_id="q1-final-1",
            )
        ),
        # Q2: ask-user -> (reply) -> delegate -> host.volumes_usage -> answer -> answer-user
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "ask-user",
                {"question": "Уточните, какой том проверить на web-01?"},
                call_id="q2-ask-1",
            )
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "delegate",
                {"server-name": "web-01", "prompt": "Проверь заполнение томов за последний час."},
                call_id="q2-del-1",
            )
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "host.volumes_usage",
                {"window": {"start": "2026-04-10T08:00:00Z", "end": "2026-04-10T09:05:00Z"}},
                call_id="q2-read-1",
            )
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "answer",
                {"text": "Том /var/lib/postgresql заполнен на 81%."},
                call_id="q2-ans-1",
            )
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "Второй ответ по web-01: том /var/lib/postgresql на 81%."
                        + (f" [{private_canary}]" if private_canary else "")
                    )
                },
                call_id="q2-final-1",
            )
        ),
    ]
    client = _make_scripted_client(q_steps, fixture_ref="o04-t01-orig")
    budget = SessionCallBudget.for_mode("work")
    turn_runner = TurnRunner(client, PermissiveContextGate(), admission=budget, utc_now=clock)
    reader = StrictReplayHostReader(before_delegate_outcomes=(None, None))

    def _orig_handle(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
        if ctx.call_id == "q1-read-1":
            return HandleExecutionOutput(result=obs_q1, is_fixture=True, fixture_ref="orig:q1")
        return HandleExecutionOutput(result=obs_q2, is_fixture=True, fixture_ref="orig:q2")

    deps = WorkGraphDeps(
        turn_runner=turn_runner,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=journal,
        replay_handle_handler=_orig_handle,
        host_reader_factory=lambda _t, _c: reader,
        local_agent_projection_loader=lambda _t: _sample_local_projection(),
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget,
        env="eval",
        is_fixture=True,
        fixture_ref="orig:t01",
        clock_fn=clock,
        run_id_factory=make_replay_sequence_factory(["run-q1", "run-q2"], label="runs"),
        turn_id_factory=make_replay_sequence_factory(
            ["t-q1-1", "t-q1-l1", "t-q1-l2", "t-q1-2", "t-q2-1", "t-q2-2", "t-q2-l1", "t-q2-l2", "t-q2-3"],
            label="turns",
        ),
        model_call_id_factory=make_replay_sequence_factory(
            ["mc-q1-1", "mc-q1-2", "mc-q1-3", "mc-q1-4", "mc-q2-1", "mc-q2-2", "mc-q2-3", "mc-q2-4", "mc-q2-5"],
            label="mcs",
        ),
        wait_id_factory=make_replay_sequence_factory(["wait-q1-prompt", "wait-q2-ask", "wait-q2-prompt"], label="waits"),
    )
    graph = compile_work_graph(deps, checkpointer=InMemorySaver())
    cfg: dict[str, Any] = {"configurable": {"thread_id": session_id}}

    # Execute Q1 under request 1
    req1 = journal.start_request(
        scope_kind="session",
        scope_id=session_id,
        request_kind="work_prompt",
        request_id="req-t01-q1",
        ts=clock(),
        clock_source="scenario_clock",
        env="eval",
    )
    await graph.ainvoke(
        {
            "session_id": session_id,
            "servers": _sample_servers_wire(),
            "initial_prompt": "Проверь CPU на web-01",
            "initial_prompt_received_at": clock().isoformat(),
        },
        config=cfg,
    )
    snap_after_q1 = await graph.aget_state(cfg)
    journal.finish_request(
        req1.request_id,
        outcome="completed",
        ts=clock(),
        clock_source="scenario_clock",
    )

    # Execute Q2 under request 2 (with explicit wait_ns & minimal_e2e_ns distinct from scenario clock!)
    q2_prompt_text = (
        f"Проверь диск на web-01 ({private_canary})" if private_canary else "Проверь диск на web-01"
    )
    req2 = journal.start_request(
        scope_kind="session",
        scope_id=session_id,
        request_kind="work_prompt",
        request_id="req-t01-q2",
        ts=clock(),
        clock_source="scenario_clock",
        env="eval",
    )
    await graph.ainvoke(
        Command(resume={"kind": "prompt", "text": q2_prompt_text, "wait_id": "wait-q1-prompt", "received_at": "2026-04-10T09:05:00Z"}),
        config=cfg,
    )
    await graph.ainvoke(
        Command(resume={"kind": "reply", "text": "Проверь /var/lib/postgresql", "wait_id": "wait-q2-ask", "received_at": "2026-04-10T09:06:00Z"}),
        config=cfg,
    )
    journal.record_minimal_e2e_measurement(
        request_id=req2.request_id,
        minimal_e2e_ns=6_000_000_000,
        method="sender_monotonic_ns",
        ts=clock(),
        clock_source="scenario_clock",
    )
    journal.finish_request(
        req2.request_id,
        outcome="completed",
        ts=clock(),
        clock_source="scenario_clock",
    )
    # Stamp explicit distinct wall timing on request_records to prove original_timing stays untouched!
    with Session(engine) as db_s:
        row2 = db_s.get(RequestRecordRow, req2.request_id)
        assert row2 is not None
        row2.duration_ns = 10_000_000_000
        row2.wait_ns = 4_000_000_000
        db_s.commit()

    bundle_dir = tmp_path / "bundle_t01"
    exp_res = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=bundle_dir,
        scope_keys=[("session", session_id)],
        bundle_id="bundle-o04-t01",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "wait_prompt",
                "trace_id": req2.trace_id,
                "session_id": session_id,
                "expected_wait_id": "wait-q1-prompt",
                "snapshot_state": dict(snap_after_q1.values),
                "initial_model_calls": 4,
                "local_server_projections": {"web-01": _sample_local_projection()},
                "user_inputs": [
                    {"kind": "prompt", "text": q2_prompt_text, "wait_id": "wait-q1-prompt", "received_at": "2026-04-10T09:05:00Z"},
                    {"kind": "reply", "text": "Проверь /var/lib/postgresql", "wait_id": "wait-q2-ask", "received_at": "2026-04-10T09:06:00Z"},
                ],
            }
        ],
    )
    engine.dispose()
    db_path.unlink()
    assert not db_path.exists()
    assert req1.trace_id and req2.trace_id and req1.trace_id != req2.trace_id
    return bundle_dir, req1.trace_id, req2.trace_id, exp_res.inventory_sha256, session_id


# ---------------------------------------------------------------------------
# Deliverable 1: O-01-T09 & O-02-T13
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_o01_t09_direct_node_isolate_two_repeats_baseline_seq_and_zero_sli_pollution(
    tmp_path: Path,
) -> None:
    """O-01-T09: 2 direct node-isolate runs (repeat 1 vs 2) -> 2 roots, baseline_seq isolation, 0 VIEW ev rows."""
    db_path = tmp_path / "o01_t09.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    journal = JournalStore(engine, env="eval", series_id="o01-t09-series")

    pre_calls = [
        {
            "call_id": "pre-call-1",
            "handle": "host.now_resources",
            "arguments": {},
            "result": {
                "data": [{"cpu_pct": 20.0}],
                "observed_at": "2026-10-27T09:50:00+03:00",
                "warnings": [],
                "truncated": False,
            },
        }
    ]
    handle_fixtures = {
        "host.path_size": {
            "data": [{"path": "/var/log", "size_bytes": 1048576}],
            "observed_at": "2026-10-27T10:00:00+03:00",
            "warnings": [],
            "truncated": False,
        }
    }
    pkg, lv = _make_ni_local_package(pre_tool_calls=pre_calls, handle_fixtures=handle_fixtures)

    results = []
    for rep in (1, 2):
        client = _make_scripted_client(
            [
                build_scripted_tool_reply("host.path_size", {"path": "/var/log"}, call_id=f"c-ps-{rep}"),
                build_scripted_tool_reply("answer", {"text": f"Размер /var/log 1 МБ (r={rep})."}, call_id=f"c-ans-{rep}"),
            ],
            seed=rep,
            fixture_ref=f"o01-t09-r{rep}",
        )
        res = await run_node_isolate_variant(
            pkg=pkg,
            variant=lv,
            repeat=rep,
            attempt_client=client,
            context_gate=PermissiveContextGate(),
            role_prompts={"local": "Инструкция локального агента"},
            role_prompt_hashes={"local": "1" * 64},
            journal_store=journal,
        )
        results.append(res)

    r1, r2 = results
    assert r1.request_id is not None and r2.request_id is not None
    assert r1.request_id != r2.request_id
    assert r1.trace_id is not None and r2.trace_id is not None
    assert r1.trace_id != r2.trace_id

    # Verify technical request_records in SQLite
    with Session(engine) as db_s:
        rr1 = db_s.get(RequestRecordRow, r1.request_id)
        rr2 = db_s.get(RequestRecordRow, r2.request_id)
        assert rr1 is not None and rr2 is not None
        assert rr1.request_kind == "eval_node_isolate"
        assert rr2.request_kind == "eval_node_isolate"
        assert rr1.repeat_no == 1 and rr2.repeat_no == 2
        assert bool(rr1.sli_excluded) is True and bool(rr2.sli_excluded) is True
        # ZERO production SLI pollution in VIEW ev!
        sli_count = db_s.execute(text("SELECT COUNT(*) FROM ev")).scalar_one()
        assert sli_count == 0

    # Strict baseline_seq separation: pre-history stays outside new_events and outside technical root!
    for res in (r1, r2):
        assert res.baseline_seq >= 2
        assert any(e.call_id == "pre-call-1" for e in res.prior_events)
        assert all(e.call_id != "pre-call-1" for e in res.new_events)
        assert all(e.request_id is None for e in res.prior_events)
        assert all(e.request_id == res.request_id for e in res.new_events)
        assert all(e.trace_id == res.trace_id for e in res.new_events)
        assert all(e.sli_excluded is True for e in res.new_events)
        # Fixture handle override provenance is visible!
        handle_fin = [e for e in res.new_events if e.kind == "tool.finished" and e.payload.get("name") == "host.path_size"]
        assert len(handle_fin) == 1
        assert handle_fin[0].is_fixture is True
        assert handle_fin[0].fixture_ref is not None and "input.json" in handle_fin[0].fixture_ref

    # Also verify build_node_isolate_executor injects a configured JournalStore & exports strict v2 bundle!
    injected_stores: list[JournalStore] = []
    bundle_root = tmp_path / "ni_bundles"

    def _js_factory(_item: BaselineExecutionItem) -> JournalStore:
        e_sub = create_sqlite_engine("sqlite:///:memory:")
        create_schema(e_sub)
        js = JournalStore(e_sub, env="eval", series_id="configured-ni-series")
        injected_stores.append(js)
        return js

    ni_exec = build_node_isolate_executor(
        tests_dir=TESTS_DIR,
        attempt_client_factory=lambda _it, _bid: _make_scripted_client(
            [
                build_scripted_tool_reply(
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
                    call_id="c-vol-1",
                ),
                build_scripted_tool_reply("answer", {"text": "Все тома проверены."}, call_id="c-ans-1"),
            ]
        ),
        bundle_export_root=bundle_root,
        run_id="configured-ni-series",
        journal_store_factory=_js_factory,
    )
    item = BaselineExecutionItem(
        stage="node_isolate",
        order_index=1,
        test_id="main/node-isolate/local/handle-choice/01-disk-usage",
        test_hash="a" * 64,
        variant="default",
        repeat=1,
        seed=42,
        kind="node-isolate",
        stand=None,
        role="local",
        metrics=("local-handle-choice",),
        diagnostic_metrics=(),
    )
    ni_out = await aresolve_maybe_awaitable(
        ni_exec(
            item,
            RunBuildIdentity(
                candidate_id="qwen38-27b",
                model_tag=QWEN38_27B_PROFILE.model_tag,
                runtime_tag_digest="sha256:eval-stand-placeholder",
                gguf_sha256="a" * 64,
                modelfile_sha256="b" * 64,
                ollama_version="0.40.21",
                num_ctx=QWEN38_27B_PROFILE.num_ctx,
                num_predict=QWEN38_27B_PROFILE.num_predict,
                temperature=QWEN38_27B_PROFILE.temperature,
                top_p=QWEN38_27B_PROFILE.top_p,
                top_k=QWEN38_27B_PROFILE.top_k,
                think=QWEN38_27B_PROFILE.think,
                truncate=QWEN38_27B_PROFILE.truncate,
                seed=42,
            ),
            {"local": load_local_agent_prompt().text},
            {"local": "1" * 64},
        )
    )
    assert len(injected_stores) == 1
    assert ni_out["request_id"] is not None
    assert len(ni_out["trace_ids"]) == 1
    assert ni_out["replay_bundle_path"] is not None
    assert ni_out["replay_bundle_inventory_sha256"] is not None
    assert len(ni_out["model_dispatch_validations"]) == 2
    exported_ni_dir = bundle_root / Path(ni_out["replay_bundle_path"]).name
    ver_ni = load_and_verify_replay_bundle(
        exported_ni_dir,
        target_trace_id=ni_out["trace_ids"][0],
        expected_inventory_sha256=ni_out["replay_bundle_inventory_sha256"],
    )
    assert ver_ni.ok is True
    assert ver_ni.full_replay_verified is True
    engine.dispose()


@pytest.mark.asyncio
async def test_o02_t13_direct_node_isolate_and_system_begin_role_turn_no_fake_delegate_zero_http(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-02-T13: Direct node-isolate & system runs emit begin_role_turn events, 0 fake delegate, 0 HTTP POSTs."""
    # 1. Verify _make_sqlite_env forwards telemetry/series_id/monotonic_ns_fn context
    eng_sys, _repo_sys, j_sys, _dbp, _log = _make_sqlite_env(
        tmp_path,
        "o02_t13.sqlite",
        series_id="o02-t13-series",
        monotonic_ns_fn=lambda: 123_456_789,
    )
    assert j_sys.series_id == "o02-t13-series"
    assert j_sys.now_monotonic_ns() == 123_456_789

    # 2. Direct node-isolate with pre-history
    pkg, lv = _make_ni_local_package(
        pre_tool_calls=[
            {
                "call_id": "pre-h-1",
                "handle": "host.now_resources",
                "arguments": {},
                "result": {
                    "data": [{"cpu_pct": 12.0}],
                    "observed_at": "2026-10-27T09:50:00+03:00",
                    "warnings": [],
                    "truncated": False,
                },
            }
        ]
    )
    ni_client = _make_scripted_client(
        [build_scripted_tool_reply("answer", {"text": "Проверено по данным хоста."}, call_id="ni-ans-1")],
        fixture_ref="o02-t13-ni",
    )
    ni_res = await run_node_isolate_variant(
        pkg=pkg,
        variant=lv,
        repeat=1,
        attempt_client=ni_client,
        context_gate=PermissiveContextGate(),
        role_prompts={"local": "Инструкция локального агента"},
        role_prompt_hashes={"local": "2" * 64},
        journal_store=j_sys,
    )
    ni_kinds = [e.kind for e in ni_res.new_events]
    assert "turn.started" in ni_kinds
    assert "state.read" in ni_kinds
    assert "turn.finished" in ni_kinds
    assert not any(e.kind in ("agent.started", "agent.finished") for e in ni_res.new_events)
    assert not any(
        e.kind in ("tool.started", "tool.finished") and e.payload.get("name") == "delegate"
        for e in ni_res.new_events
    )

    # 3. Direct system run with ScriptedAttemptClient (0 real HTTP POSTs!)
    sys_state = LocalAgentRunState(
        thread_id="sys-o02-t13",
        run_id="run-sys-1",
        parent_call_id="direct-eval-ctx",
        server_id="srv-1c",
        server_tags=("host",),
        prompt="Проверь доступность диска.",
        server_projection=project_local_agent_server(
            {
                "server-name": "srv-1c",
                "ip": "192.0.2.15",
                "user": "evalbot",
                "full-desc": "Сервер 1С",
                "tags": ["host"],
                "tags-full-desc": {"host": "Ubuntu 24.04"},
            }
        ),
        quotas=LocalAgentQuotas(read_remaining=20),
    )
    sys_client = _make_scripted_client(
        [build_scripted_tool_reply("answer", {"text": "Диск в норме."}, call_id="sys-ans-1")],
        fixture_ref="o02-t13-system",
    )
    sys_outcome, sys_events, _ = await run_system_i06_scenario(
        test_id="system/direct/o02-t13",
        test_hash="c" * 64,
        variant="A",
        repeat=1,
        role="local_agent",
        state=sys_state,
        instruction="Инструкция локального агента",
        scripted_client=sys_client,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
        journal_store=j_sys,
    )
    assert sys_outcome.status == "pass"
    assert sys_outcome.details["http_requests_count"] == 0
    assert sys_outcome.details["request_id"] is not None
    assert sys_outcome.details["trace_id"] is not None
    sys_kinds = [e.kind for e in sys_events if e.request_id == sys_outcome.details["request_id"]]
    assert "turn.started" in sys_kinds
    assert "state.read" in sys_kinds
    assert "turn.finished" in sys_kinds
    assert not any(
        e.kind in ("tool.started", "tool.finished") and e.payload.get("name") == "delegate"
        for e in sys_events
    )
    model_evs = [e for e in sys_events if e.kind in ("model.started", "model.finished")]
    assert len(model_evs) == 2
    assert all(e.is_fixture is True and e.fixture_ref for e in model_evs)
    assert len(httpx_mock.get_requests()) == 0
    eng_sys.dispose()


# ---------------------------------------------------------------------------
# Deliverable 2: O-03-T05 (`EvalJournalDispatchSink` Parity & Honesty)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_o03_t05_eval_journal_dispatch_sink_invalid_param_zero_override_and_od002_kwargs() -> None:
    """O-03-T05: Early invalid-param (NUL byte) -> 0 override calls, is_fixture=False, fixture_ref=None; valid fixture -> is_fixture=True + OD-002 kwargs."""
    # Branch 1: local agent -> host.path_size with NUL byte, then valid host.path_size
    local_override_calls: list[tuple[str, dict[str, Any]]] = []
    pkg_l, lv_l = _make_ni_local_package(
        handle_fixtures={
            "host.path_size": {
                "data": [{"path": "/var/log", "size_bytes": 2048}],
                "observed_at": "2026-10-27T10:00:00+03:00",
                "warnings": [],
                "truncated": False,
            }
        }
    )
    client_l = _make_scripted_client(
        [
            build_scripted_tool_reply("host.path_size", {"path": "/var/log/\x00bad"}, call_id="c-nul-local"),
            build_scripted_tool_reply("host.path_size", {"path": "/var/log"}, call_id="c-ok-local"),
            build_scripted_tool_reply("answer", {"text": "Готово."}, call_id="c-ans-local"),
        ],
        fixture_ref="o03-t05-local",
    )
    res_l = await run_node_isolate_variant(
        pkg=pkg_l,
        variant=lv_l,
        repeat=1,
        attempt_client=client_l,
        context_gate=PermissiveContextGate(),
        role_prompts={"local": "Инструкция локального агента"},
        role_prompt_hashes={"local": "1" * 64},
        on_handle_override_called=lambda h, a: local_override_calls.append((h, dict(a))),
    )
    # Override was called ONLY ONCE (for valid /var/log), NEVER for NUL-byte invalid-param!
    assert len(local_override_calls) == 1
    assert local_override_calls[0][1]["path"] == "/var/log"

    fin_by_cid = {e.call_id: e for e in res_l.new_events if e.kind == "tool.finished"}
    ev_nul = fin_by_cid["c-nul-local"]
    assert ev_nul.payload["outcome"] == "error"
    assert ev_nul.payload["error"]["code"] == "invalid-param"
    assert ev_nul.is_fixture is False
    assert ev_nul.fixture_ref is None
    assert ev_nul.payload.get("telemetry_meta", {}).get("pre_execution_invalid_param") is True
    assert ev_nul.payload.get("tool_class") is not None
    assert ev_nul.payload.get("wire_str") is not None
    assert ev_nul.payload.get("safe_output") is not None
    assert ev_nul.duration_ns is not None

    ev_ok = fin_by_cid["c-ok-local"]
    assert ev_ok.payload["outcome"] == "ok"
    assert ev_ok.is_fixture is True
    assert ev_ok.fixture_ref is not None
    assert ev_ok.payload.get("wire_str") is not None
    assert ev_ok.payload.get("tool_class") is not None
    assert ev_ok.payload.get("safe_output") is not None

    # Branch 2: inspector -> insp.path_check with NUL byte -> 0 override calls, is_fixture=False, fixture_ref=None!
    insp_override_calls: list[tuple[str, dict[str, Any]]] = []
    pkg_i = LoadedPackage(
        test_id="init/node-isolate/inspector/o03-t05",
        requested_test_id="init/node-isolate/inspector/o03-t05",
        leaf_dir=REPO_ROOT,
        kind="node-isolate",
        role="inspector",
        codes=(),
        step=None,
        chain_path=None,
        variants={},
        computed_test_hash=None,
        expected_test_hash=None,
        executable=True,
    )
    lv_i = LoadedVariant(
        variant="A",
        portion="minimum",
        exclude_reason=None,
        executable=True,
        input_path="input.json",
        input_data={
            "form": {"ip": "192.0.2.15", "user": "evalbot", "description": "Проверка пути"},
            "handle_fixtures": {
                "insp.path_check": {
                    "data": [{"path": "/etc/nginx", "exists": True}],
                    "observed_at": "2026-10-27T10:00:00+03:00",
                    "warnings": [],
                    "truncated": False,
                }
            },
        },
        expected_raw=None,
        expected_action=None,
        metrics={},
    )
    client_i = _make_scripted_client(
        [
            build_scripted_tool_reply("insp.path_check", {"path": "/etc/\x00bad"}, call_id="c-nul-insp"),
            build_scripted_tool_reply("ask-user", {"question": "Уточните путь."}, call_id="c-ask-insp"),
        ],
        fixture_ref="o03-t05-insp",
    )
    res_i = await run_node_isolate_variant(
        pkg=pkg_i,
        variant=lv_i,
        repeat=1,
        attempt_client=client_i,
        context_gate=PermissiveContextGate(),
        role_prompts={"inspector": "Инструкция инспектора"},
        role_prompt_hashes={"inspector": "3" * 64},
        on_handle_override_called=lambda h, a: insp_override_calls.append((h, dict(a))),
    )
    assert len(insp_override_calls) == 0
    insp_fin = [e for e in res_i.new_events if e.kind == "tool.finished" and e.call_id == "c-nul-insp"]
    assert len(insp_fin) == 1
    assert insp_fin[0].payload["error"]["code"] == "invalid-param"
    assert insp_fin[0].is_fixture is False
    assert insp_fin[0].fixture_ref is None


# ---------------------------------------------------------------------------
# Deliverable 3: Live-Style Strict v2 Pre-Reset Bundle Export & TTFT/GPU Fields
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_o06_live_style_strict_v2_pre_reset_bundle_export_and_ttft_gpu_observation(
    tmp_path: Path,
) -> None:
    """Deliverable 3: baseline_executors + orchestrator export strict v2 O-04 bundles BEFORE reset + persist TTFT/GPU & anchors."""
    from stackhand.eval.baseline_executors import build_baseline_stage_executor

    run_dir = tmp_path / "runs" / "o06-v2-export-check"
    stand_cfg = StandExecutionConfig(
        stand_mode="virtual",
        context_gate_mode="permissive",
        export_bundles=True,
        bundle_export_root=run_dir / "bundles",
        is_scripted_model=False,
        gpu_rate_usd_per_hour=0.50,
        gpu_rate_source="rd003_default",
    )

    def _stub_client_factory(item: Any, _bid: Any) -> ScriptedAttemptClient:
        if item.stage == "node_isolate":
            return _make_scripted_client(
                [
                    build_scripted_tool_reply(
                        "host.volumes_usage",
                        {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
                        call_id="c-v2-vol-1",
                    ),
                    build_scripted_tool_reply("answer", {"text": "Все тома проверены."}, call_id="c-v2-ans-1"),
                ],
                seed=int(item.seed),
                fixture_ref="v2-ni",
            )
        return _make_scripted_client(
            [
                build_scripted_tool_reply(
                    "answer-user",
                    {"text": "Сводка по серверу готова."},
                    call_id="c-v2-e2e-ans",
                )
            ],
            seed=int(item.seed),
            fixture_ref="v2-e2e",
        )

    fake_gpu = StaticFakeGpuSampler(active_gpu_time_ns=1_800_000_000, source="fake_nvml")
    stage_exec = build_baseline_stage_executor(
        profile="qwen38-27b",
        tests_dir=TESTS_DIR,
        stand_config=stand_cfg,
        attempt_client_factory=_stub_client_factory,
        gpu_sampler=fake_gpu,
        run_id="o06-v2-export-check",
    )

    orch = BaselineCycleOrchestrator(
        BaselineCycleConfig(
            candidate_profile="qwen38-27b",
            run_id="o06-v2-export-check",
            runs_dir=tmp_path / "runs",
            tests_dir=TESTS_DIR,
            prompts_dir=PROMPTS_DIR,
            stand_reports_dir=REPO_ROOT / DEFAULT_STAND_REPORTS_DIR,
            phase="infer",
            planned_repeats=1,
            repeat_list=(1,),
            stages=("working_e2e", "node_isolate"),
            test_ids=(
                "main/e2e/info/05-disk-usage-1c",
                "main/node-isolate/local/handle-choice/01-disk-usage",
            ),
            include_chains=False,
            stand_config=stand_cfg,
            gpu_hourly_rate_usd=0.50,
        ),
        item_executor=stage_exec,
        gpu_sampler=fake_gpu,
    )
    await orch.arun()

    obs_lines = [
        json.loads(line)
        for line in (run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(obs_lines) == 2

    anchors_path = run_dir / "bundle_anchors.json"
    assert anchors_path.is_file()
    anchors_doc = json.loads(anchors_path.read_text(encoding="utf-8"))
    forbidden_ips = set(load_forbidden_public_ip_map().keys())

    for rec in obs_lines:
        assert_no_secrets(rec, path="$.obs")
        rec_str = json.dumps(rec, ensure_ascii=False)
        assert ("/" + "Users/") not in rec_str
        for bad_ip in forbidden_ips:
            assert bad_ip not in rec_str

        rel_bpath = rec.get("replay_bundle_path")
        inv_sha = rec.get("replay_bundle_inventory_sha256")
        assert isinstance(rel_bpath, str) and rel_bpath.startswith("bundles/")
        assert isinstance(inv_sha, str) and len(inv_sha) == 64
        assert anchors_doc["by_path"][rel_bpath] == inv_sha
        assert isinstance(rec.get("trace_ids"), list) and len(rec["trace_ids"]) >= 1
        assert isinstance(rec.get("model_dispatch_validations"), list) and len(rec["model_dispatch_validations"]) >= 1

        # Verify all 8 required strict v2 files + bundle_inventory.json survived SQLite disposal!
        bdir = run_dir / rel_bpath
        assert bdir.is_dir()
        for req_f in (*STRICT_BUNDLE_REQUIRED_FILES, INVENTORY_FILENAME):
            assert (bdir / req_f).is_file(), f"Missing {req_f} in {bdir}"
        ver = load_and_verify_replay_bundle(
            bdir,
            target_trace_id=rec["trace_ids"][0],
            expected_inventory_sha256=inv_sha,
        )
        assert ver.ok is True
        assert ver.full_replay_verified is True

        # Verify GPU provenance fields are surfaced honestly
        gm = rec["gpu_measurement"]
        assert "gpu_source" in gm
        assert "gpu_complete" in gm
        assert "gpu_rate_usd_per_hour" in gm
        assert "gpu_rate_source" in gm


# ---------------------------------------------------------------------------
# Deliverable 4 & 5: ALL 11 O-04 Acceptance Checks (O-04-T01 .. O-04-T11)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_o04_t01_two_request_work_chat_resume_second_request_twice_idempotent(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T01: 2-request work chat, SQLite deleted, replay ONLY 2nd request TWICE via A-13 seed_work_graph_at_wait_prompt."""
    bundle_dir, trace_1, trace_2, inv_sha, _sid = await _record_two_request_work_chat_bundle(tmp_path)

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep_a = await areplay_trace_strict(
            bundle_dir,
            trace_id=trace_2,
            expected_inventory_sha256=inv_sha,
        )
        rep_b = await areplay_trace_strict(
            bundle_dir,
            trace_id=trace_2,
            expected_inventory_sha256=inv_sha,
        )
    finally:
        pytest_socket.enable_socket()

    for rep in (rep_a, rep_b):
        assert rep.status == "matched", rep.to_dict()
        assert rep.full_replay_verified is True
        assert rep.replay_mode == "work_graph_wait_prompt"
        assert rep.final_reply_matched is True
        assert rep.actual_close_reason is None  # new prompt admitted without session.closed!
        assert rep.model_queue_usage["consumed"] == 5  # ONLY Q2's 5 model calls, NEVER Q1's 4!
        assert rep.model_queue_usage["remaining"] == 0
        assert rep.handle_queue_usage["consumed"] == 1
        assert rep.executed_child_runs == ("run-q2",)  # Q1's run-q1 NEVER ran!
        assert rep.immutability is not None and rep.immutability["unchanged"] is True
        assert rep.isolation is not None and rep.isolation["isolated"] is True
        assert rep.original_timing is not None
        assert rep.original_timing["duration_ns"] == 10_000_000_000
        assert rep.original_timing["wait_ns"] == 4_000_000_000
        assert rep.original_timing["minimal_e2e_ns"] == 6_000_000_000
        assert rep.replay_journal_sli_excluded is True

    assert rep_a.expected_final_reply_sha256 == rep_b.actual_final_reply_sha256
    assert trace_1 != trace_2
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t02_mr1e_work01_exact_run2_read2_and_wrong_window_or_run_rejected(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T02: Select run-2/read-2 (81%, warnings, truncated=True) without fallback to run-1/read-1 (45%); reject wrong window/run."""
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    sid = "sess-o04-t02"
    clock = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 10, 0, 0, tzinfo=UTC), 200), label="t02")
    journal.open_session(sid, mode="work", ts=clock(), clock_source="scenario_clock", env="eval")

    w1 = {"start": "2026-04-10T08:00:00Z", "end": "2026-04-10T09:00:00Z"}
    w2 = {"start": "2026-04-10T09:00:00Z", "end": "2026-04-10T10:00:00Z"}
    obs_r1 = Observation(
        period=Window(start=w1["start"], end=w1["end"]),
        data=[{"mount": "/", "used_pct": 45.0}],
        warnings=[],
        truncated=False,
    )
    obs_r2 = Observation(
        period=Window(start=w2["start"], end=w2["end"]),
        data=[{"mount": "/", "used_pct": 81.0}],
        warnings=["retention_gap_warning"],
        truncated=True,
    )

    steps = [
        # Run 1
        ScriptedStep(outcome=make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Окно 1"}, call_id="del-1")),
        ScriptedStep(outcome=make_scripted_tool_reply("host.volumes_usage", {"window": w1}, call_id="read-1")),
        ScriptedStep(outcome=make_scripted_tool_reply("answer", {"text": "45%"}, call_id="ans-1")),
        # Run 2
        ScriptedStep(outcome=make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Окно 2"}, call_id="del-2")),
        ScriptedStep(outcome=make_scripted_tool_reply("host.volumes_usage", {"window": w2}, call_id="read-2")),
        ScriptedStep(outcome=make_scripted_tool_reply("answer", {"text": "81% (усечено)"}, call_id="ans-2")),
        ScriptedStep(outcome=make_scripted_tool_reply("answer-user", {"text": "Во втором окне 81%, были предупреждения."}, call_id="fin-1")),
    ]
    client = _make_scripted_client(steps, fixture_ref="o04-t02")
    budget = SessionCallBudget.for_mode("work")
    turn_runner = TurnRunner(client, PermissiveContextGate(), admission=budget, utc_now=clock)
    reader = StrictReplayHostReader(before_delegate_outcomes=(None, None))

    def _orig_h(ctx: HandleReplayCallContext) -> HandleExecutionOutput:
        if ctx.run_id == "run-1" and ctx.call_id == "read-1":
            return HandleExecutionOutput(result=obs_r1, is_fixture=True, fixture_ref="t02:r1")
        if ctx.run_id == "run-2" and ctx.call_id == "read-2":
            return HandleExecutionOutput(result=obs_r2, is_fixture=True, fixture_ref="t02:r2")
        raise AssertionError(f"Unexpected handle ctx: {ctx}")

    deps = WorkGraphDeps(
        turn_runner=turn_runner,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=journal,
        replay_handle_handler=_orig_h,
        host_reader_factory=lambda _t, _c: reader,
        local_agent_projection_loader=lambda _t: _sample_local_projection(),
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget,
        env="eval",
        is_fixture=True,
        fixture_ref="t02:orig",
        clock_fn=clock,
        run_id_factory=make_replay_sequence_factory(["run-1", "run-2"], label="runs"),
        turn_id_factory=make_replay_sequence_factory([f"t-{i}" for i in range(1, 10)], label="turns"),
        model_call_id_factory=make_replay_sequence_factory([f"mc-{i}" for i in range(1, 10)], label="mcs"),
        wait_id_factory=make_replay_sequence_factory(["wait-end"], label="waits"),
    )
    graph = compile_work_graph(deps, checkpointer=InMemorySaver())
    init_state = {
        "session_id": sid,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Сравни заполнение диска в двух окнах на web-01",
        "initial_prompt_received_at": clock().isoformat(),
    }
    req = journal.start_request(scope_kind="session", scope_id=sid, request_kind="work_prompt", ts=clock(), clock_source="scenario_clock", env="eval")
    await graph.ainvoke(init_state, config={"configurable": {"thread_id": sid}})
    journal.finish_request(req.request_id, outcome="completed", ts=clock(), clock_source="scenario_clock")

    bdir = tmp_path / "bundle_t02"
    exp = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=bdir,
        scope_keys=[("session", sid)],
        bundle_id="bundle-o04-t02",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "work_initial",
                "trace_id": req.trace_id,
                "session_id": sid,
                "initial_state": init_state,
                "local_server_projections": {"web-01": _sample_local_projection()},
            }
        ],
    )
    engine.dispose()

    # 1. Exact replay passes and preserves warnings & truncated=True on run-2/read-2
    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep_ok = await areplay_trace_strict(bdir, trace_id=req.trace_id, expected_inventory_sha256=exp.inventory_sha256)
    finally:
        pytest_socket.enable_socket()
    assert rep_ok.status == "matched"
    assert rep_ok.full_replay_verified is True
    assert rep_ok.handle_queue_usage["consumed"] == 2

    # 2. Tamper recorded handle window in events.json (re-anchored copy) -> rejected BEFORE returning neighbor!
    bad_win_dir = tmp_path / "bundle_t02_bad_win"
    shutil.copytree(bdir, bad_win_dir)
    evs_path = bad_win_dir / "events.json"
    evs_list = json.loads(evs_path.read_text(encoding="utf-8"))
    for ev in evs_list:
        if ev.get("kind") == "tool.finished" and ev.get("call_id") == "read-2":
            ev["payload"]["args"]["window"]["start"] = "2026-04-10T09:15:00Z"
    evs_path.write_text(json.dumps(evs_list, ensure_ascii=False, indent=2), encoding="utf-8")
    new_anchor_win = _recompute_local_inventory(bad_win_dir)
    rep_bad_win = await areplay_trace_strict(bad_win_dir, trace_id=req.trace_id, expected_inventory_sha256=new_anchor_win)
    assert rep_bad_win.status == "diverged"
    assert rep_bad_win.first_divergence is not None
    assert rep_bad_win.first_divergence["field"] == "handle.window"
    assert rep_bad_win.handle_queue_usage["consumed"] == 1  # read-2 cursor NOT advanced!

    # 3. Tamper recorded run_id on read-2 -> rejected (ZERO fallback to run-1/read-1!)
    bad_run_dir = tmp_path / "bundle_t02_bad_run"
    shutil.copytree(bdir, bad_run_dir)
    evs_path2 = bad_run_dir / "events.json"
    evs_list2 = json.loads(evs_path2.read_text(encoding="utf-8"))
    for ev in evs_list2:
        if ev.get("kind") == "tool.finished" and ev.get("call_id") == "read-2":
            ev["run_id"] = "run-999"
    evs_path2.write_text(json.dumps(evs_list2, ensure_ascii=False, indent=2), encoding="utf-8")
    new_anchor_run = _recompute_local_inventory(bad_run_dir)
    rep_bad_run = await areplay_trace_strict(bad_run_dir, trace_id=req.trace_id, expected_inventory_sha256=new_anchor_run)
    assert rep_bad_run.status == "diverged"
    assert rep_bad_run.first_divergence is not None
    assert rep_bad_run.first_divergence["field"] == "handle.lookup_key"
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t03_network_retry_schema_error_missing_validation_copy_budget_and_stop(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T03: Network retry sharing model_call_id, schema mismatch (1/0/0/0), missing validation copy, budget NotSent, Stop cancel."""
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    sid = "sess-o04-t03"
    clock = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 11, 0, 0, tzinfo=UTC), 80), label="t03")
    journal.open_session(sid, mode="work", ts=clock(), clock_source="scenario_clock", env="eval")

    # Attempt 1: network failure; Attempt 2 (same model_call_id!): invalid arg type (text=123 instead of str);
    # Turn 2 (new model_call_id!): corrected valid answer-user!
    steps = [
        ScriptedStep(outcome=Failure(kind="network", elapsed_ns=2_000_000, detail="transient_reset")),
        ScriptedStep(
            outcome=make_scripted_raw_reply(
                tool_calls=[
                    {
                        "type": "function",
                        "function": {"name": "answer-user", "arguments": {"text": 123}},
                    }
                ],
            )
        ),
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "answer-user",
                {"text": "Исправленный ответ пользователю."},
                call_id="ok-final-1",
            )
        ),
    ]
    client = _make_scripted_client(steps, fixture_ref="o04-t03")
    budget = SessionCallBudget.for_mode("work")
    turn_runner = TurnRunner(client, PermissiveContextGate(), admission=budget, utc_now=clock)
    deps = WorkGraphDeps(
        turn_runner=turn_runner,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=journal,
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget,
        env="eval",
        is_fixture=True,
        fixture_ref="t03:orig",
        clock_fn=clock,
        turn_id_factory=make_replay_sequence_factory(["turn-1", "turn-2"], label="turns"),
        model_call_id_factory=make_replay_sequence_factory(["mc-1", "mc-2"], label="mcs"),
        wait_id_factory=make_replay_sequence_factory(["wait-end"], label="waits"),
    )
    graph = compile_work_graph(deps, checkpointer=InMemorySaver())
    init_state = {
        "session_id": sid,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Ответь на вопрос по web-01",
        "initial_prompt_received_at": clock().isoformat(),
    }
    req = journal.start_request(scope_kind="session", scope_id=sid, request_kind="work_prompt", ts=clock(), clock_source="scenario_clock", env="eval")
    await graph.ainvoke(init_state, config={"configurable": {"thread_id": sid}})
    journal.finish_request(req.request_id, outcome="completed", ts=clock(), clock_source="scenario_clock")

    # Export intact bundle first
    bdir_intact = tmp_path / "bundle_t03_intact"
    exp_intact = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=bdir_intact,
        scope_keys=[("session", sid)],
        bundle_id="bundle-o04-t03",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[{"kind": "work_initial", "trace_id": req.trace_id, "session_id": sid, "initial_state": init_state}],
    )
    rep_intact = await areplay_trace_strict(
        bdir_intact,
        trace_id=req.trace_id,
        expected_inventory_sha256=exp_intact.inventory_sha256,
    )
    assert rep_intact.status == "matched"
    assert rep_intact.full_replay_verified is True
    assert rep_intact.model_queue_usage["consumed"] == 3
    # Verify bad-type reply preserved exact 1/0/0/0 validation + field path
    orig_by_mc = {v["model_call_id"]: v for v in rep_intact.original_dispatch_validations}
    assert orig_by_mc["mc-1"]["fmt_json"] == 1
    assert orig_by_mc["mc-1"]["fmt_schema"] == 0
    assert orig_by_mc["mc-1"]["format_valid"] == 0
    assert orig_by_mc["mc-1"]["executed"] == 0
    assert orig_by_mc["mc-1"]["first_problem"] is not None

    # Now delete the corrected reply's validation row from SQLite BEFORE exporting a copy!
    with Session(engine) as db_s:
        mc2_row = db_s.get(ModelDispatchValidationRow, ("session", sid, "mc-2"))
        assert mc2_row is not None
        db_s.delete(mc2_row)
        db_s.commit()

    bdir_missing_val = tmp_path / "bundle_t03_missing_val"
    exp_miss = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=bdir_missing_val,
        scope_keys=[("session", sid)],
        bundle_id="bundle-o04-t03-missing-val",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[{"kind": "work_initial", "trace_id": req.trace_id, "session_id": sid, "initial_state": init_state}],
    )
    engine.dispose()

    # Control replay still runs and proves control check succeeded while original validation is flagged incomplete!
    rep_miss = await areplay_trace_strict(
        bdir_missing_val,
        trace_id=req.trace_id,
        expected_inventory_sha256=exp_miss.inventory_sha256,
        allow_partial_dispatch_validations=True,
    )
    assert rep_miss.original_validations_incomplete is True
    assert "mc-2" in rep_miss.missing_original_validations
    assert rep_miss.full_replay_verified is False
    ctrl_by_mc = {v["model_call_id"]: v for v in rep_miss.control_dispatch_validations}
    assert ctrl_by_mc["mc-2"]["format_valid"] == 1
    assert ctrl_by_mc["mc-2"]["executed"] == 1

    # Part (c): Budget refusal (NotSent) consumes 0 responses; Stop during in-flight attempt cancels without reply!
    eng_stop = create_sqlite_engine("sqlite:///:memory:")
    create_schema(eng_stop)
    j_stop = JournalStore(eng_stop, env="eval")
    sid_s = "sess-o04-t03-stop"
    clk_s = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 11, 30, 0, tzinfo=UTC), 40), label="t03s")
    j_stop.open_session(sid_s, mode="work", ts=clk_s(), clock_source="scenario_clock", env="eval")
    req_s = j_stop.start_request(scope_kind="session", scope_id=sid_s, request_kind="work_prompt", ts=clk_s(), clock_source="scenario_clock", env="eval")

    wait_ev = asyncio.Event()
    stop_client = _make_scripted_client(
        [ScriptedStep(outcome=make_scripted_tool_reply("answer-user", {"text": "Не должно вернуться"}, call_id="never"), wait_event=wait_ev)],
        fixture_ref="o04-t03-stop",
    )
    budget_s = SessionCallBudget.for_mode("work")
    tr_s = TurnRunner(stop_client, PermissiveContextGate(), admission=budget_s, utc_now=clk_s)
    deps_s = WorkGraphDeps(
        turn_runner=tr_s,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=j_stop,
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget_s,
        env="eval",
        is_fixture=True,
        fixture_ref="t03:stop",
        clock_fn=clk_s,
        turn_id_factory=make_replay_sequence_factory(["turn-s1"], label="ts"),
        model_call_id_factory=make_replay_sequence_factory(["mc-s1"], label="mcs"),
    )
    g_s = compile_work_graph(deps_s, checkpointer=InMemorySaver())
    init_s = {
        "session_id": sid_s,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Останови эту попытку",
        "initial_prompt_received_at": clk_s().isoformat(),
    }
    task_s = asyncio.create_task(g_s.ainvoke(init_s, config={"configurable": {"thread_id": sid_s}}))
    await asyncio.sleep(0.05)
    task_s.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task_s
    j_stop.finish_request(req_s.request_id, outcome="cancelled", close_reason="stopped", ts=clk_s(), clock_source="scenario_clock")

    bdir_stop = tmp_path / "bundle_t03_stop"
    exp_stop = export_strict_v2_replay_bundle_from_journal(
        j_stop,
        output_dir=bdir_stop,
        scope_keys=[("session", sid_s)],
        bundle_id="bundle-o04-t03-stop",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[{"kind": "work_initial", "trace_id": req_s.trace_id, "session_id": sid_s, "initial_state": init_s}],
    )
    eng_stop.dispose()

    rep_stop = await areplay_trace_strict(
        bdir_stop,
        trace_id=req_s.trace_id,
        expected_inventory_sha256=exp_stop.inventory_sha256,
    )
    assert rep_stop.actual_outcome == "cancelled"
    assert rep_stop.actual_close_reason == "stopped"
    assert rep_stop.actual_final_reply_sha256 is None  # Zero fabricated reply on Stop!

    # Part (d): Budget refusal (NotSent / model_limit) consumes 0 responses in replay!
    eng_bud = create_sqlite_engine("sqlite:///:memory:")
    create_schema(eng_bud)
    j_bud = JournalStore(eng_bud, env="eval")
    sid_b = "sess-o04-t03-budget"
    clk_b = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 11, 45, 0, tzinfo=UTC), 30), label="t03b")
    j_bud.open_session(sid_b, mode="work", ts=clk_b(), clock_source="scenario_clock", env="eval")
    req_b = j_bud.start_request(scope_kind="session", scope_id=sid_b, request_kind="work_prompt", ts=clk_b(), clock_source="scenario_clock", env="eval")
    bud_client = _make_scripted_client([], fixture_ref="o04-t03-budget")
    budget_exhausted = SessionCallBudget.for_mode("work", used=100)
    tr_b = TurnRunner(bud_client, PermissiveContextGate(), admission=budget_exhausted, utc_now=clk_b)
    deps_b = WorkGraphDeps(
        turn_runner=tr_b,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=j_bud,
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget_exhausted,
        env="eval",
        is_fixture=True,
        fixture_ref="t03:budget",
        clock_fn=clk_b,
        turn_id_factory=make_replay_sequence_factory(["turn-b1"], label="tb"),
        model_call_id_factory=make_replay_sequence_factory(["mc-b1"], label="mcb"),
    )
    g_b = compile_work_graph(deps_b, checkpointer=InMemorySaver())
    init_b = {
        "session_id": sid_b,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Лимит исчерпан",
        "initial_prompt_received_at": clk_b().isoformat(),
    }
    out_b = await g_b.ainvoke(init_b, config={"configurable": {"thread_id": sid_b}})
    assert out_b.get("close_reason") == "model_limit"
    j_bud.close_session(sid_b, reason="model_limit", ts=clk_b(), clock_source="scenario_clock")
    j_bud.finish_request(req_b.request_id, outcome="closed", close_reason="model_limit", ts=clk_b(), clock_source="scenario_clock")
    assert bud_client.consumed_count == 0

    bdir_bud = tmp_path / "bundle_t03_budget"
    exp_bud = export_strict_v2_replay_bundle_from_journal(
        j_bud,
        output_dir=bdir_bud,
        scope_keys=[("session", sid_b)],
        bundle_id="bundle-o04-t03-budget",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "work_initial",
                "trace_id": req_b.trace_id,
                "session_id": sid_b,
                "initial_state": init_b,
                "initial_model_calls": 100,
            }
        ],
    )
    eng_bud.dispose()

    rep_bud = await areplay_trace_strict(
        bdir_bud,
        trace_id=req_b.trace_id,
        expected_inventory_sha256=exp_bud.inventory_sha256,
    )
    assert rep_bud.status == "matched"
    assert rep_bud.actual_close_reason == "model_limit"
    assert rep_bud.model_queue_usage["consumed"] == 0
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t04_pre_delegate_ssh_failure_vs_in_subgraph_handle_error(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T04: Pre-delegate SSH failure -> 0 child runs; in-subgraph HandleError -> real local_agent receives exact HandleError."""
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    sid = "sess-o04-t04"
    clock = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 12, 0, 0, tzinfo=UTC), 80), label="t04")
    journal.open_session(sid, mode="work", ts=clock(), clock_source="scenario_clock", env="eval")

    # Trace A: before_delegate raises TransportFailure -> 0 child runs!
    steps_a = [
        ScriptedStep(outcome=make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Проверь хост"}, call_id="del-ssh-fail")),
        ScriptedStep(outcome=make_scripted_tool_reply("answer-user", {"text": "Не удалось подключиться по SSH к web-01."}, call_id="ans-ssh-fail")),
    ]
    client_a = _make_scripted_client(steps_a, fixture_ref="o04-t04-a")
    budget_a = SessionCallBudget.for_mode("work")
    tr_a = TurnRunner(client_a, PermissiveContextGate(), admission=budget_a, utc_now=clock)
    reader_a = StrictReplayHostReader(
        before_delegate_outcomes=(TransportFailure("auth-rejected", "SSH auth rejected", "auth rejected"),)
    )
    deps_a = WorkGraphDeps(
        turn_runner=tr_a,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=journal,
        host_reader_factory=lambda _t, _c: reader_a,
        local_agent_projection_loader=lambda _t: _sample_local_projection(),
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget_a,
        env="eval",
        is_fixture=True,
        fixture_ref="t04:a",
        clock_fn=clock,
        turn_id_factory=make_replay_sequence_factory(["ta-1", "ta-2"], label="ta"),
        model_call_id_factory=make_replay_sequence_factory(["mca-1", "mca-2"], label="mca"),
        wait_id_factory=make_replay_sequence_factory(["wa-1"], label="wa"),
    )
    init_a = {
        "session_id": sid,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Проверь web-01 (отказ SSH)",
        "initial_prompt_received_at": clock().isoformat(),
    }
    req_a = journal.start_request(scope_kind="session", scope_id=sid, request_kind="work_prompt", ts=clock(), clock_source="scenario_clock", env="eval")
    await compile_work_graph(deps_a, checkpointer=InMemorySaver()).ainvoke(init_a, config={"configurable": {"thread_id": sid}})
    journal.finish_request(req_a.request_id, outcome="completed", ts=clock(), clock_source="scenario_clock")

    bdir_a = tmp_path / "bundle_t04_a"
    exp_a = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=bdir_a,
        scope_keys=[("session", sid)],
        bundle_id="bundle-o04-t04-a",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "work_initial",
                "trace_id": req_a.trace_id,
                "session_id": sid,
                "initial_state": init_a,
                "local_server_projections": {"web-01": _sample_local_projection()},
            }
        ],
    )
    engine.dispose()

    # Trace B: before_delegate succeeds -> local_agent receives HandleError(code='no-data-for-period')!
    engine_b = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine_b)
    journal_b = JournalStore(engine_b, env="eval")
    sid_b = "sess-o04-t04-b"
    clock_b = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 12, 30, 0, tzinfo=UTC), 80), label="t04b")
    journal_b.open_session(sid_b, mode="work", ts=clock_b(), clock_source="scenario_clock", env="eval")
    err_nodata = HandleError(
        code="no-data-for-period",
        comment="Нет данных за период.",
        example="Попробуйте расширить окно запроса.",
    )
    steps_b = [
        ScriptedStep(outcome=make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Проверь историю"}, call_id="del-ok")),
        ScriptedStep(
            outcome=make_scripted_tool_reply(
                "host.volumes_usage",
                {"window": {"start": "2026-04-10T10:00:00Z", "end": "2026-04-10T11:00:00Z"}},
                call_id="read-err-1",
            )
        ),
        ScriptedStep(outcome=make_scripted_tool_reply("answer", {"text": "Данных за период нет."}, call_id="loc-ans-b")),
        ScriptedStep(outcome=make_scripted_tool_reply("answer-user", {"text": "На web-01 нет данных за указанный период."}, call_id="orch-ans-b")),
    ]
    client_b = _make_scripted_client(steps_b, fixture_ref="o04-t04-b")
    budget_b = SessionCallBudget.for_mode("work")
    tr_b = TurnRunner(client_b, PermissiveContextGate(), admission=budget_b, utc_now=clock_b)
    reader_b = StrictReplayHostReader(before_delegate_outcomes=(None,))
    deps_b = WorkGraphDeps(
        turn_runner=tr_b,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=journal_b,
        replay_handle_handler=lambda _ctx: HandleExecutionOutput(result=err_nodata, is_fixture=True, fixture_ref="t04:err"),
        host_reader_factory=lambda _t, _c: reader_b,
        local_agent_projection_loader=lambda _t: _sample_local_projection(),
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget_b,
        env="eval",
        is_fixture=True,
        fixture_ref="t04:b",
        clock_fn=clock_b,
        run_id_factory=make_replay_sequence_factory(["run-err-1"], label="rb"),
        turn_id_factory=make_replay_sequence_factory(["tb-1", "tb-2", "tb-3", "tb-4"], label="tb"),
        model_call_id_factory=make_replay_sequence_factory(["mcb-1", "mcb-2", "mcb-3", "mcb-4"], label="mcb"),
        wait_id_factory=make_replay_sequence_factory(["wb-1"], label="wb"),
    )
    init_b = {
        "session_id": sid_b,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Проверь историю на web-01",
        "initial_prompt_received_at": clock_b().isoformat(),
    }
    req_b = journal_b.start_request(scope_kind="session", scope_id=sid_b, request_kind="work_prompt", ts=clock_b(), clock_source="scenario_clock", env="eval")
    await compile_work_graph(deps_b, checkpointer=InMemorySaver()).ainvoke(init_b, config={"configurable": {"thread_id": sid_b}})
    journal_b.finish_request(req_b.request_id, outcome="completed", ts=clock_b(), clock_source="scenario_clock")

    bdir_b = tmp_path / "bundle_t04_b"
    exp_b = export_strict_v2_replay_bundle_from_journal(
        journal_b,
        output_dir=bdir_b,
        scope_keys=[("session", sid_b)],
        bundle_id="bundle-o04-t04-b",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "work_initial",
                "trace_id": req_b.trace_id,
                "session_id": sid_b,
                "initial_state": init_b,
                "local_server_projections": {"web-01": _sample_local_projection()},
            }
        ],
    )
    engine_b.dispose()

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep_a = await areplay_trace_strict(bdir_a, trace_id=req_a.trace_id, expected_inventory_sha256=exp_a.inventory_sha256)
        rep_b = await areplay_trace_strict(bdir_b, trace_id=req_b.trace_id, expected_inventory_sha256=exp_b.inventory_sha256)
    finally:
        pytest_socket.enable_socket()

    assert rep_a.status == "matched"
    assert rep_a.executed_child_runs == ()  # ZERO child runs on pre-delegate SSH failure!
    assert rep_b.status == "matched"
    assert rep_b.executed_child_runs == ("run-err-1",)  # Real local_agent subgraph ran & got HandleError!
    assert rep_b.handle_queue_usage["consumed"] == 1
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t05_add_server_card_edit_duplicate_confirm_and_rollback_isolated(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T05: Add-server replay with card edit, duplicate confirm (1 consent), success + rollback + missing receipt halt."""
    # Sentinel "working DB" file that MUST stay byte-unchanged!
    working_db = tmp_path / "working_prod.sqlite"
    working_db.write_bytes(b"UNCHANGED-WORKING-DB-SENTINEL")
    working_db_before = hashlib.sha256(working_db.read_bytes()).hexdigest()

    async def _build_add_bundle(name: str, *, succeed: bool, drop_receipt: bool = False) -> tuple[Path, str, str]:
        eng = create_sqlite_engine("sqlite:///:memory:")
        create_schema(eng)
        repo = ServerRepository(eng)
        journal = JournalStore(eng, env="eval")
        sid = f"sess-add-{name}"
        op_id = f"op-add-{name}"
        srv_id = f"srv-add-{name}"
        clk = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 13, 0, 0, tzinfo=UTC), 200), label=f"add-{name}")
        journal.open_session(sid, mode="add", operation_id=op_id, ts=clk(), clock_source="scenario_clock", env="eval")

        insp_obs = Observation(
            observed_at="2026-04-10T13:00:00Z",
            data=[{"os": "Ubuntu 24.04 LTS"}],
        )
        steps = [
            ScriptedStep(outcome=make_scripted_tool_reply("insp.os", {}, call_id="i-os-1")),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "submit",
                    {
                        "full-desc": "Сервер мониторинга Ubuntu 24.04",
                        "tags": ["host"],
                        "tags-full-desc": {"host": "Ubuntu 24.04 LTS"},
                    },
                    call_id="i-sub-1",
                )
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "confirmation",
                    {
                        "server-name": "srv-alpha",
                        "short-desc": "Сервер мониторинга",
                        "tags-short-desc": {"host": "Ubuntu 24.04"},
                    },
                    call_id="c-card-1",
                )
            ),
            ScriptedStep(
                outcome=make_scripted_tool_reply(
                    "confirmation",
                    {
                        "server-name": "srv-alpha-prod",
                        "short-desc": "Продакшн-сервер мониторинга",
                        "tags-short-desc": {"host": "Ubuntu 24.04 LTS"},
                    },
                    call_id="c-card-2",
                )
            ),
        ]
        client = _make_scripted_client(steps, fixture_ref=f"add-{name}")
        budget = SessionCallBudget.for_mode("add")
        tr = TurnRunner(client, PermissiveContextGate(), admission=budget, utc_now=clk)

        install_receipt_dict: dict[str, Any] = (
            {
                "receipt_kind": "install_receipt",
                "operation_id": op_id,
                "server_id": srv_id,
                "outcome": "ready",
                "applied": ["telegraf", "cpu.jsonl"],
                "records": [
                    {
                        "profile": "host",
                        "src": "cpu",
                        "kind": "periodic",
                        "v": "1",
                        "observed": "2026-04-10T13:05:00Z",
                        "new_write": True,
                    }
                ],
                "residual": [],
                "failure_step": None,
                "warning": None,
            }
            if succeed
            else {
                "receipt_kind": "install_receipt",
                "operation_id": op_id,
                "server_id": srv_id,
                "outcome": "failed_clean",
                "applied": [],
                "records": [],
                "residual": [],
                "failure_step": "install_package_failed",
                "warning": None,
            }
        )
        comp_receipt_dict: dict[str, Any] = {
            "receipt_kind": "compensation_receipt",
            "outcome": "cleaned",
            "residual": [],
            "detail": "Rolled back cleanly.",
        }
        spec_dict: dict[str, Any] = {
            "receipt_kind": "install_manifest_spec",
            "manifest_version": "1",
            "supported_tags": ["host"],
            "required_sources": [
                {
                    "profile": "host",
                    "src": "cpu",
                    "kind": "periodic",
                    "v": "1",
                }
            ],
        }
        recheck_dict: dict[str, Any] = {"receipt_kind": "rights_recheck", "ok": True}

        inst_obj = InstallReceipt(
            operation_id=op_id,
            server_id=srv_id,
            outcome=install_receipt_dict["outcome"],
            records=tuple(install_receipt_dict["records"]),
            applied=tuple(install_receipt_dict["applied"]),
            residual=(),
            failure_step=install_receipt_dict["failure_step"],
            warning=install_receipt_dict["warning"],
        )
        installer = StrictReplayInstaller(
            install_receipts=(inst_obj,),
            compensation_receipts=(
                CompensationReceipt(outcome="cleaned", residual=(), detail="Rolled back cleanly."),
            ),
        )
        rechecker = StrictReplayRightsRechecker((RightsRecheckResult(ok=True), RightsRecheckResult(ok=True)))
        hreader = StrictReplayHostReader()
        mspec = InstallManifestSpec(
            manifest_version="1",
            supported_tags=("host",),
            required_sources=(RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v="1"),),
        )
        deps = AddGraphDeps(
            turn_runner=tr,
            inspector_instruction=load_inspector_prompt(),
            curator_instruction=load_curator_prompt(),
            server_repo=repo,
            journal=journal,
            replay_handle_handler=lambda _ctx: HandleExecutionOutput(result=insp_obs, is_fixture=True, fixture_ref=f"add:{name}:os"),
            host_reader_factory=lambda _f, _c: hreader,
            rights_rechecker=rechecker,
            installer=installer,
            manifest_spec_factory=lambda _p: mspec,
            transport_credentials=ReplaySentinelCredentials(),
            admission_factory=lambda _s, _m, _i: budget,
            env="eval",
            is_fixture=True,
            fixture_ref=f"add:{name}",
            clock_fn=clk,
            turn_id_factory=make_replay_sequence_factory(["ti-1", "ti-2", "tc-1", "tc-2"], label="ta"),
            model_call_id_factory=make_replay_sequence_factory(["mci-1", "mci-2", "mcc-1", "mcc-2"], label="mca"),
            wait_id_factory=make_replay_sequence_factory(["wait-card-1", "wait-card-2"], label="wa"),
            operation_id_factory=make_replay_sequence_factory([op_id], label="ops"),
            server_id_factory=make_replay_sequence_factory([srv_id], label="srvs"),
        )
        g = compile_add_graph(deps, checkpointer=InMemorySaver())
        init_add = {
            "session_id": sid,
            "operation_id": op_id,
            "preflight_status": "admitted",
            "admitted_form": {"ip": "192.0.2.50", "user": "evalbot", "description": "Новый сервер"},
            "others": [],
        }
        cfg_a = {"configurable": {"thread_id": sid}}
        req = journal.start_request(scope_kind="session", scope_id=sid, request_kind="add_session", ts=clk(), clock_source="scenario_clock", env="eval")
        await g.ainvoke(init_add, config=cfg_a)
        await g.ainvoke(
            Command(resume={"type": "remark", "text": "Переименуй в srv-alpha-prod", "wait_id": "wait-card-1", "revision": 1, "received_at": "2026-04-10T13:03:00Z"}),
            config=cfg_a,
        )
        out_add = await g.ainvoke(
            Command(resume={"type": "confirm", "command_id": "cmd-confirm-1", "wait_id": "wait-card-2", "revision": 2}),
            config=cfg_a,
        )
        if out_add.get("close_reason"):
            journal.close_session(
                sid,
                reason=str(out_add["close_reason"]),
                ts=clk(),
                clock_source="scenario_clock",
            )
        journal.finish_request(
            req.request_id,
            outcome="closed",
            close_reason="added" if succeed else "install_failed",
            ts=clk(),
            clock_source="scenario_clock",
        )

        # Include DUPLICATE confirm input in recorded user_inputs to test idempotent 1-consent delivery!
        receipts_payload = [recheck_dict, recheck_dict, spec_dict]
        if not drop_receipt:
            receipts_payload.append(install_receipt_dict)
            receipts_payload.append(comp_receipt_dict)

        bdir = tmp_path / f"bundle_t05_{name}"
        exp = export_strict_v2_replay_bundle_from_journal(
            journal,
            output_dir=bdir,
            scope_keys=[("session", sid)],
            bundle_id=f"bundle-o04-t05-{name}",
            manifest_extra=_make_manifest_extra(),
            state_snapshots=[
                {
                    "kind": "add_initial",
                    "trace_id": req.trace_id,
                    "session_id": sid,
                    "initial_state": init_add,
                    "user_inputs": [
                        {"type": "remark", "text": "Переименуй в srv-alpha-prod", "wait_id": "wait-card-1", "revision": 1, "received_at": "2026-04-10T13:03:00Z"},
                        {"type": "confirm", "command_id": "cmd-confirm-1", "wait_id": "wait-card-2", "revision": 2},
                        {"type": "confirm", "command_id": "cmd-confirm-1", "wait_id": "wait-card-2", "revision": 2},
                    ],
                }
            ],
            receipts=receipts_payload,
        )
        eng.dispose()
        return bdir, req.trace_id, exp.inventory_sha256

    b_ok, tid_ok, sha_ok = await _build_add_bundle("ok", succeed=True)
    b_fail, tid_fail, sha_fail = await _build_add_bundle("fail", succeed=False)
    b_miss, tid_miss, sha_miss = await _build_add_bundle("miss", succeed=True, drop_receipt=True)

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep_ok = await areplay_trace_strict(b_ok, trace_id=tid_ok, expected_inventory_sha256=sha_ok)
        rep_fail = await areplay_trace_strict(b_fail, trace_id=tid_fail, expected_inventory_sha256=sha_fail)
        rep_miss = await areplay_trace_strict(b_miss, trace_id=tid_miss, expected_inventory_sha256=sha_miss)
    finally:
        pytest_socket.enable_socket()

    assert rep_ok.status == "matched", rep_ok.to_dict()
    assert rep_ok.full_replay_verified is True
    assert rep_ok.consent_count == 1  # Duplicate confirm deduplicated to 1 consent!
    assert rep_ok.install_count == 1
    assert rep_ok.actual_close_reason == "added"
    assert len(rep_ok.saved_server_ids) == 1

    assert rep_fail.status == "matched", rep_fail.to_dict()
    assert rep_fail.actual_close_reason == "install_failed"
    assert rep_fail.saved_server_ids == ()

    assert rep_miss.status == "insufficient_data"
    assert rep_miss.full_replay_verified is False
    assert rep_miss.insufficient_data_reason is not None
    assert "missing_install_receipt" in rep_miss.insufficient_data_reason

    # Working DB sentinel stayed 100% untouched!
    assert hashlib.sha256(working_db.read_bytes()).hexdigest() == working_db_before
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t06_corrupt_missing_tampered_and_manifest_mismatch_rejected_pre_graph(
    tmp_path: Path,
) -> None:
    """O-04-T06: Missing files/events, duplicate seq/JSON key, corrupt checksum, re-checksummed parent_call_id, prompt hash mismatch, unknown trace_id, legacy v1."""
    bundle_dir, _t1, trace_2, inv_sha, _sid = await _record_two_request_work_chat_bundle(tmp_path)

    # 1. Missing completeness.json
    c1 = tmp_path / "t06_no_comp"
    shutil.copytree(bundle_dir, c1)
    (c1 / "completeness.json").unlink()
    r1 = await areplay_trace_strict(c1, trace_id=trace_2, expected_inventory_sha256=inv_sha)
    assert r1.status == "rejected" and r1.entered_graph is False and r1.full_replay_verified is False

    # 2. Missing state_snapshots.json
    c2 = tmp_path / "t06_no_snap"
    shutil.copytree(bundle_dir, c2)
    (c2 / "state_snapshots.json").unlink()
    r2 = await areplay_trace_strict(c2, trace_id=trace_2, expected_inventory_sha256=inv_sha)
    assert r2.status == "rejected" and r2.entered_graph is False

    # 3. Missing reply event (deleted from events.json, re-checksummed locally) -> seq_gap / missing reply!
    c3 = tmp_path / "t06_missing_reply"
    shutil.copytree(bundle_dir, c3)
    evs3 = json.loads((c3 / "events.json").read_text(encoding="utf-8"))
    evs3 = [e for e in evs3 if not (e.get("kind") == "model.finished" and e.get("model_call_id") == "mc-q2-5")]
    (c3 / "events.json").write_text(json.dumps(evs3), encoding="utf-8")
    a3 = _recompute_local_inventory(c3)
    r3 = await areplay_trace_strict(c3, trace_id=trace_2, expected_inventory_sha256=a3)
    assert r3.status == "rejected" and r3.entered_graph is False

    # 4. Duplicate seq in events.json
    c4 = tmp_path / "t06_dup_seq"
    shutil.copytree(bundle_dir, c4)
    evs4 = json.loads((c4 / "events.json").read_text(encoding="utf-8"))
    dup_ev = dict(evs4[0])
    dup_ev["event_id"] = "evt-dup-seq-extra"
    evs4.append(dup_ev)
    (c4 / "events.json").write_text(json.dumps(evs4), encoding="utf-8")
    a4 = _recompute_local_inventory(c4)
    r4 = await areplay_trace_strict(c4, trace_id=trace_2, expected_inventory_sha256=a4)
    assert r4.status == "rejected" and r4.entered_graph is False
    assert any(i["code"] == "duplicate_seq" for i in r4.verification_issues)

    # 5. Duplicate JSON key in manifest.json
    c5 = tmp_path / "t06_dup_json_key"
    shutil.copytree(bundle_dir, c5)
    (c5 / "manifest.json").write_text('{"schema_version": 2, "env": "eval", "env": "eval"}', encoding="utf-8")
    a5 = _recompute_local_inventory(c5)
    r5 = await areplay_trace_strict(c5, trace_id=trace_2, expected_inventory_sha256=a5)
    assert r5.status == "rejected" and r5.entered_graph is False
    assert any(i["code"] == "duplicate_json_key" for i in r5.verification_issues)

    # 6. Corrupted checksum (modified events.json without updating inventory)
    c6 = tmp_path / "t06_bad_checksum"
    shutil.copytree(bundle_dir, c6)
    (c6 / "events.json").write_text((c6 / "events.json").read_text(encoding="utf-8") + " ", encoding="utf-8")
    r6 = await areplay_trace_strict(c6, trace_id=trace_2, expected_inventory_sha256=inv_sha)
    assert r6.status == "rejected" and r6.entered_graph is False

    # 7. Tamper ONLY parent_call_id AND recompute local inventory -> caught by external BundleRegistryAnchor!
    c7 = tmp_path / "t06_tamper_parent_call_id"
    shutil.copytree(bundle_dir, c7)
    evs7 = json.loads((c7 / "events.json").read_text(encoding="utf-8"))
    for ev in evs7:
        if ev.get("parent_call_id"):
            ev["parent_call_id"] = "tampered-parent-call-id"
            break
    (c7 / "events.json").write_text(json.dumps(evs7), encoding="utf-8")
    _recompute_local_inventory(c7)
    anchor = BundleRegistryAnchor({"bundle-o04-t01": inv_sha})
    r7 = await areplay_trace_strict(c7, trace_id=trace_2, registry_anchor=anchor)
    assert r7.status == "rejected" and r7.entered_graph is False
    assert any("anchor" in i["code"] or "parent_call_id" in i["code"] for i in r7.verification_issues)

    # 8. Modified prompt hash in runtime_manifest (12-axis incompatibility)
    bad_rt_manifest = _make_manifest_extra(prompt_hashes={"orchestrator": "f" * 64, "local": "2" * 64, "inspector": "3" * 64, "curator": "4" * 64})
    r8 = await areplay_trace_strict(
        bundle_dir,
        trace_id=trace_2,
        expected_inventory_sha256=inv_sha,
        runtime_manifest=bad_rt_manifest,
    )
    assert r8.status == "rejected" and r8.entered_graph is False
    assert r8.manifest_compatibility is not None and r8.manifest_compatibility["compatible"] is False
    assert "prompt_hashes" in r8.manifest_compatibility["incompatible_axes"]

    # 9. Unknown trace_id
    r9 = await areplay_trace_strict(bundle_dir, trace_id="deadbeef" * 4, expected_inventory_sha256=inv_sha)
    assert r9.status == "rejected" and r9.entered_graph is False
    assert any(i["code"] == "unknown_trace_id" for i in r9.verification_issues)

    # 10. Legacy v1 partial bundle -> inspect_only=True, full_replay_verified=False!
    c10 = tmp_path / "t06_legacy_v1"
    c10.mkdir()
    (c10 / "manifest.json").write_text(json.dumps({"schema_version": 1, "env": "eval", "bundle_id": "legacy-1"}), encoding="utf-8")
    (c10 / "observations.jsonl").write_text("{}\n", encoding="utf-8")
    r10 = await areplay_trace_strict(c10, trace_id=trace_2)
    assert r10.status == "inspect_only"
    assert r10.inspect_only is True
    assert r10.full_replay_verified is False
    assert r10.entered_graph is False


@pytest.mark.asyncio
async def test_o04_t07_state_mutation_wire_key_reorder_queue_overrun_and_leftover(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T07: State mutation, reordered wire_str keys (equal JSON, diff bytes) before next POST, queue overrun & leftover."""
    bundle_dir, _t1, trace_2, inv_sha, _sid = await _record_two_request_work_chat_bundle(tmp_path)

    # 1. State mutation on intact fixture -> exact first divergence reported, original verdict preserved!
    def _mutate_state(payload: dict[str, Any]) -> dict[str, Any]:
        if payload.get("field_name") == "quotas":
            out = dict(payload)
            out["after_safe"] = {"tampered_quota": 999}
            return out
        return payload

    r_mut = await areplay_trace_strict(
        bundle_dir,
        trace_id=trace_2,
        expected_inventory_sha256=inv_sha,
        state_write_mutator=_mutate_state,
    )
    assert r_mut.status == "diverged"
    assert r_mut.first_divergence is not None
    assert r_mut.first_divergence["divergence_kind"] == "state_field"
    assert r_mut.original_verdict_preserved is True

    # 2. Reordered JSON keys in wire_str (semantically equal JSON, different raw bytes) -> caught BEFORE next POST!
    reordered_wire = json.dumps(
        {
            "truncated": True,
            "warnings": ["partial_window_warning"],
            "period": {"end": "2026-04-10T09:05:00Z", "start": "2026-04-10T08:00:00Z"},
            "data": [{"used_pct": 81.0, "mount": "/var/lib/postgresql"}],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    r_raw = await areplay_trace_strict(
        bundle_dir,
        trace_id=trace_2,
        expected_inventory_sha256=inv_sha,
        wire_override_by_call_id={"q2-read-1": reordered_wire},
    )
    assert r_raw.status == "diverged"
    assert r_raw.first_divergence is not None
    assert r_raw.first_divergence["divergence_kind"] == "wire_str_raw_bytes"
    assert r_raw.first_divergence["detected_before_next_model"] is True
    assert r_raw.first_divergence["raw_vs_semantic"]["semantic_equal"] is True
    assert r_raw.first_divergence["raw_vs_semantic"]["raw_bytes_equal"] is False
    # Caught BEFORE popping the next model response (only 3 of 5 consumed)!
    assert r_raw.model_queue_usage["consumed"] == 3

    # 3. Queue overrun (extra attempt past exhaustion)
    r_over = await areplay_trace_strict(
        bundle_dir,
        trace_id=trace_2,
        expected_inventory_sha256=inv_sha,
        drop_last_model_step=True,
    )
    assert r_over.status == "diverged"
    assert r_over.first_divergence is not None
    assert r_over.first_divergence["divergence_kind"] == "queue_exhausted"

    # 4. Queue leftover (unused response remaining in queue)
    r_left = await areplay_trace_strict(
        bundle_dir,
        trace_id=trace_2,
        expected_inventory_sha256=inv_sha,
        extra_model_steps=(
            ScriptedStep(outcome=make_scripted_tool_reply("answer-user", {"text": "Лишний шаг"}, call_id="extra")),
        ),
    )
    assert r_left.status == "diverged"
    assert r_left.first_divergence is not None
    assert r_left.first_divergence["divergence_kind"] == "queue_leftover"
    assert r_left.model_queue_usage["remaining"] == 1
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t08_five_boundary_isolation_positive_selftest_client_export_and_cli(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """O-04-T08: 5-boundary isolation == 0, positive self-test == 1 per stub, client export forbidden, zero canary leak, CLI replay-trace."""
    canary = "PRIVATE_ENGINEER_SECRET_CANARY_XYZ_777"
    bundle_dir, _t1, trace_2, inv_sha, _sid = await _record_two_request_work_chat_bundle(
        tmp_path,
        private_canary=canary,
    )
    before = compute_bundle_directory_digest(bundle_dir)

    # 1. Replay under ReplayIsolationGuard + httpx_mock + pytest-socket
    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        with pytest.raises(pytest_socket.SocketBlockedError):
            socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        with ReplayIsolationGuard() as guard:
            rep = await areplay_trace_strict(
                bundle_dir,
                trace_id=trace_2,
                expected_inventory_sha256=inv_sha,
                forbidden_canaries=(canary,),
                isolation_guard=guard,
            )
            iso_with_httpx = guard.build_report(httpx_mock=httpx_mock)
    finally:
        pytest_socket.enable_socket()

    assert rep.status == "matched"
    assert rep.full_replay_verified is True
    assert iso_with_httpx.isolated is True
    assert iso_with_httpx.httpx_requests_count == 0
    assert all(c.call_count == 0 for c in iso_with_httpx.boundary_counts.values())
    assert verify_bundle_immutability(before, compute_bundle_directory_digest(bundle_dir)).unchanged is True
    # Zero private canary or secrets in serialized report!
    rep_json = json.dumps(rep.to_dict(), ensure_ascii=False)
    assert canary not in rep_json
    assert_no_secrets(rep.to_dict(), path="$.rep")

    # 2. Positive self-test: intentionally trigger ALL 5 boundaries inside ReplayIsolationGuard -> each caught & counter >= 1!
    import asyncssh
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    from stackhand.eval.judge import CodexJudgeClient
    from stackhand.handles import SystemToolkitInstaller
    from stackhand.inference import OllamaAttempt

    with ReplayIsolationGuard() as selftest_guard:
        with pytest.raises(ExternalBoundaryViolationError) as e_ol:
            await OllamaAttempt(QWEN38_27B_PROFILE.to_model_config(seed=1)).attempt_prepared(
                PreparedRequest(payload={}, body=b"{}", model="qwen38-27b", seed=1)
            )
        assert e_ol.value.boundary == "model_http"

        with pytest.raises(ExternalBoundaryViolationError) as e_jd:
            CodexJudgeClient().invoke(system_prompt="sys", user_json="{}")
        assert e_jd.value.boundary == "codex_judge"

        with pytest.raises(ExternalBoundaryViolationError) as e_ssh:
            await asyncssh.connect("192.0.2.10")
        assert e_ssh.value.boundary == "ssh_connect"

        with pytest.raises(ExternalBoundaryViolationError) as e_inst:
            await SystemToolkitInstaller().install(
                intent=None,  # type: ignore[arg-type]
                credentials=None,  # type: ignore[arg-type]
            )
        assert e_inst.value.boundary == "toolkit_installer"

        with pytest.raises(ExternalBoundaryViolationError) as e_otlp:
            OTLPSpanExporter(endpoint="http://127.0.0.1:4318/v1/traces").export(())
        assert e_otlp.value.boundary == "otlp_exporter"

        st_rep = selftest_guard.build_report()

    assert st_rep.isolated is False
    for b_kind, counter in st_rep.boundary_counts.items():
        assert counter.call_count >= 1, f"Positive self-test failed for boundary {b_kind!r}"

    # 3. Client environment export strictly rejected (0 files written!)
    eng_cli = create_sqlite_engine("sqlite:///:memory:")
    create_schema(eng_cli)
    j_cli = JournalStore(eng_cli, env="client")
    j_cli.open_session("sess-client-1", mode="work", env="client")
    client_out = tmp_path / "client_forbidden_out"
    with pytest.raises(ClientBundleExportForbiddenError):
        export_strict_v2_replay_bundle_from_journal(j_cli, output_dir=client_out)
    assert not client_out.exists()
    eng_cli.dispose()

    # 4. CLI `stackhand-eval replay-trace` test
    rc = eval_cli_main(
        [
            "replay-trace",
            "--bundle-dir",
            str(bundle_dir),
            "--trace-id",
            trace_2,
            "--expected-inventory-sha256",
            inv_sha,
            "--json",
        ]
    )
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["status"] == "matched"
    assert cli_out["full_replay_verified"] is True
    assert cli_out["trace_id"] == trace_2


@pytest.mark.asyncio
async def test_o04_t09_child_model_limit_without_synthetic_delegate_finish_and_missing_close(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T09: Replay O-03-T11 child model_limit without synthetic delegate tool.finished; halt if closing evidence removed."""
    eng = create_sqlite_engine("sqlite:///:memory:")
    create_schema(eng)
    journal = JournalStore(eng, env="eval")
    sid = "sess-o04-t09"
    clk = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 14, 0, 0, tzinfo=UTC), 60), label="t09")
    journal.open_session(sid, mode="work", ts=clk(), clock_source="scenario_clock", env="eval")

    # Pre-seed budget at 98/100: turn 1 (orchestrator delegate = #99), turn 2 (local_agent answer = #100 -> model_limit!)
    steps = [
        ScriptedStep(outcome=make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Проверь хост"}, call_id="del-limit-1")),
        ScriptedStep(outcome=make_scripted_tool_reply("answer", {"text": "Последний ответ на лимите."}, call_id="loc-limit-1")),
    ]
    client = _make_scripted_client(steps, fixture_ref="o04-t09")
    budget = SessionCallBudget.for_mode("work", used=98)
    tr = TurnRunner(client, PermissiveContextGate(), admission=budget, utc_now=clk)
    reader = StrictReplayHostReader(before_delegate_outcomes=(None,))
    deps = WorkGraphDeps(
        turn_runner=tr,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=journal,
        host_reader_factory=lambda _t, _c: reader,
        local_agent_projection_loader=lambda _t: _sample_local_projection(),
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget,
        env="eval",
        is_fixture=True,
        fixture_ref="t09:orig",
        clock_fn=clk,
        run_id_factory=make_replay_sequence_factory(["run-limit-1"], label="rl"),
        turn_id_factory=make_replay_sequence_factory(["tl-1", "tl-2"], label="tl"),
        model_call_id_factory=make_replay_sequence_factory(["mcl-1", "mcl-2"], label="mcl"),
    )
    init_state = {
        "session_id": sid,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Проверь хост на лимите вызовов",
        "initial_prompt_received_at": clk().isoformat(),
        "initial_model_calls": 98,
    }
    req = journal.start_request(scope_kind="session", scope_id=sid, request_kind="work_prompt", ts=clk(), clock_source="scenario_clock", env="eval")
    out_t09 = await compile_work_graph(deps, checkpointer=InMemorySaver()).ainvoke(init_state, config={"configurable": {"thread_id": sid}})
    assert out_t09.get("close_reason") == "model_limit"
    journal.close_session(sid, reason="model_limit", ts=clk(), clock_source="scenario_clock")
    journal.finish_request(req.request_id, outcome="closed", close_reason="model_limit", ts=clk(), clock_source="scenario_clock")

    bdir = tmp_path / "bundle_t09"
    exp = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=bdir,
        scope_keys=[("session", sid)],
        bundle_id="bundle-o04-t09",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "work_initial",
                "trace_id": req.trace_id,
                "session_id": sid,
                "initial_state": init_state,
                "initial_model_calls": 98,
                "local_server_projections": {"web-01": _sample_local_projection()},
            }
        ],
    )
    eng.dispose()

    # Verify original events truly have NO synthetic tool.finished for delegate!
    orig_evs = json.loads((bdir / "events.json").read_text(encoding="utf-8"))
    assert not any(e.get("kind") == "tool.finished" and (e.get("payload") or {}).get("name") == "delegate" for e in orig_evs)
    assert any(e.get("kind") == "session.closed" and (e.get("payload") or {}).get("reason") == "model_limit" for e in orig_evs)

    # 1. Replay intact O-03-T11 bundle -> matches model_limit cleanly!
    rep_ok = await areplay_trace_strict(bdir, trace_id=req.trace_id, expected_inventory_sha256=exp.inventory_sha256)
    assert rep_ok.status == "matched", rep_ok.to_dict()
    assert rep_ok.actual_close_reason == "model_limit"

    # 2. Remove session.closed closing evidence in a re-anchored copy -> halts with insufficient_data!
    bdir_noclose = tmp_path / "bundle_t09_no_close"
    shutil.copytree(bdir, bdir_noclose)
    evs_nc = [e for e in orig_evs if e.get("kind") != "session.closed"]
    # Renumber seq contiguously + update completeness + trace_tree so ONLY closing evidence is missing
    for idx, ev in enumerate(evs_nc, start=1):
        ev["seq"] = idx
    (bdir_noclose / "events.json").write_text(json.dumps(evs_nc), encoding="utf-8")
    comp_nc = json.loads((bdir_noclose / "completeness.json").read_text(encoding="utf-8"))
    comp_nc["scopes"][0]["seq_end"] = len(evs_nc)
    comp_nc["scopes"][0]["event_count"] = len(evs_nc)
    comp_nc["scopes"][0]["last_event_id"] = evs_nc[-1]["event_id"]
    (bdir_noclose / "completeness.json").write_text(json.dumps(comp_nc), encoding="utf-8")
    tt_nc = json.loads((bdir_noclose / "trace_tree.json").read_text(encoding="utf-8"))
    valid_ids = {e["event_id"] for e in evs_nc}
    tt_nc["traces"][0]["spans"] = [s for s in tt_nc["traces"][0]["spans"] if s.get("event_id") in valid_ids]
    (bdir_noclose / "trace_tree.json").write_text(json.dumps(tt_nc), encoding="utf-8")
    sha_nc = _recompute_local_inventory(bdir_noclose)

    rep_nc = await areplay_trace_strict(bdir_noclose, trace_id=req.trace_id, expected_inventory_sha256=sha_nc)
    assert rep_nc.status == "insufficient_data"
    assert rep_nc.full_replay_verified is False
    assert rep_nc.insufficient_data_reason is not None and "session.closed" in rep_nc.insufficient_data_reason
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t10_context_overflow_preflight_zero_consumed_and_tool_schema_change(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T10: Replay context_overflow preflight consuming 0 responses; catch modified tool schemas BEFORE popping."""
    class _OverflowOnceGate:
        def check_prepared(
            self,
            prepared: PreparedRequest,
            *,
            num_ctx: int | None = None,
            num_predict: int | None = None,
        ) -> ContextBudgetResult:
            ctx = num_ctx or QWEN38_27B_PROFILE.num_ctx
            pred = num_predict or QWEN38_27B_PROFILE.num_predict
            max_in = ctx - pred
            sha = hashlib.sha256(prepared.body).hexdigest()
            return ContextBudgetResult(
                allowed=False,
                prepared=prepared,
                rendered_prompt=prepared.body.decode("utf-8"),
                rendered_sha256=sha,
                request_body_sha256=sha,
                input_tokens=max_in + 1,
                output_reserve=pred,
                num_ctx=ctx,
                max_input_tokens=max_in,
                not_sent=NotSent(reason="context_overflow", input_tokens=max_in + 1, attempts_sent=0),
                profile=QWEN38_27B_PROFILE,
            )

    eng = create_sqlite_engine("sqlite:///:memory:")
    create_schema(eng)
    journal = JournalStore(eng, env="eval")
    sid = "sess-o04-t10"
    clk = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 15, 0, 0, tzinfo=UTC), 40), label="t10")
    journal.open_session(sid, mode="work", ts=clk(), clock_source="scenario_clock", env="eval")

    client = _make_scripted_client([], fixture_ref="o04-t10")
    budget = SessionCallBudget.for_mode("work")
    tr = TurnRunner(client, _OverflowOnceGate(), admission=budget, utc_now=clk)
    deps = WorkGraphDeps(
        turn_runner=tr,
        instruction=load_orchestrator_prompt(),
        local_agent_instruction=load_local_agent_prompt(),
        journal=journal,
        transport_credentials=ReplaySentinelCredentials(),
        admission_factory=lambda _s, _m, _i: budget,
        env="eval",
        is_fixture=True,
        fixture_ref="t10:orig",
        clock_fn=clk,
        turn_id_factory=make_replay_sequence_factory(["t10-1"], label="t10"),
        model_call_id_factory=make_replay_sequence_factory(["mc10-1"], label="mc10"),
    )
    init_state = {
        "session_id": sid,
        "servers": _sample_servers_wire(),
        "initial_prompt": "Очень длинный контекст с переполнением",
        "initial_prompt_received_at": clk().isoformat(),
    }
    req = journal.start_request(scope_kind="session", scope_id=sid, request_kind="work_prompt", ts=clk(), clock_source="scenario_clock", env="eval")
    out_t10 = await compile_work_graph(deps, checkpointer=InMemorySaver()).ainvoke(init_state, config={"configurable": {"thread_id": sid}})
    if out_t10.get("close_reason"):
        journal.close_session(sid, reason=str(out_t10["close_reason"]), ts=clk(), clock_source="scenario_clock")
    journal.finish_request(req.request_id, outcome="closed", close_reason="internal_error", ts=clk(), clock_source="scenario_clock")

    bdir = tmp_path / "bundle_t10"
    exp = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=bdir,
        scope_keys=[("session", sid)],
        bundle_id="bundle-o04-t10",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[{"kind": "work_initial", "trace_id": req.trace_id, "session_id": sid, "initial_state": init_state}],
    )
    eng.dispose()

    # 1. Exact replay confirms preflight rejection with 0 model attempts consumed!
    rep_ok = await areplay_trace_strict(bdir, trace_id=req.trace_id, expected_inventory_sha256=exp.inventory_sha256)
    assert rep_ok.status == "matched", rep_ok.to_dict()
    assert rep_ok.model_queue_usage["consumed"] == 0
    assert len(rep_ok.preflight_checks) == 1
    assert rep_ok.preflight_checks[0]["allowed"] is False

    # 2. Mutating tool schemas at preflight is caught BEFORE consuming any response!
    def _mutate_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        mutated = list(tools)
        mutated.append({"type": "function", "function": {"name": "rogue_tool", "parameters": {"type": "object"}}})
        return mutated

    rep_bad_schema = await areplay_trace_strict(
        bdir,
        trace_id=req.trace_id,
        expected_inventory_sha256=exp.inventory_sha256,
        tool_schema_mutator=_mutate_tools,
    )
    assert rep_bad_schema.status == "diverged"
    assert rep_bad_schema.first_divergence is not None
    assert rep_bad_schema.first_divergence["divergence_kind"] == "preflight_input_mismatch"
    assert rep_bad_schema.model_queue_usage["consumed"] == 0
    assert len(httpx_mock.get_requests()) == 0


@pytest.mark.asyncio
async def test_o04_t11_direct_entry_node_isolate_two_repeats_and_system_without_rest(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-04-T11: Select trace_id of 2 node-isolate repeats (with pre-history) and 1 direct system check -> exact independent replay."""
    pre_calls = [
        {
            "call_id": "pre-hist-1",
            "handle": "host.now_resources",
            "arguments": {},
            "result": {
                "data": [{"cpu_pct": 18.0}],
                "observed_at": "2026-10-27T09:45:00+03:00",
                "warnings": [],
                "truncated": False,
            },
        }
    ]
    pkg_1, lv_1 = _make_ni_local_package(
        pre_tool_calls=pre_calls,
        handle_fixtures={
            "host.path_size": {
                "data": [{"path": "/var/log", "size_bytes": 1111}],
                "observed_at": "2026-10-27T10:00:00+03:00",
                "warnings": [],
                "truncated": False,
            }
        },
    )
    pkg_2, lv_2 = _make_ni_local_package(
        pre_tool_calls=pre_calls,
        handle_fixtures={
            "host.path_size": {
                "data": [{"path": "/var/log", "size_bytes": 2222}],
                "observed_at": "2026-10-27T10:00:00+03:00",
                "warnings": [],
                "truncated": False,
            }
        },
    )

    ni_bundles: list[tuple[Path, str, str]] = []
    for rep, (pkg, lv), size_label in (
        (1, (pkg_1, lv_1), "1111 байт"),
        (2, (pkg_2, lv_2), "2222 байт"),
    ):
        bdir = tmp_path / f"bundle_t11_ni_r{rep}"
        clk = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 16, rep, 0, tzinfo=UTC), 40), label=f"ni{rep}")
        client = _make_scripted_client(
            [
                build_scripted_tool_reply("host.path_size", {"path": "/var/log"}, call_id=f"c-ps-r{rep}"),
                build_scripted_tool_reply("answer", {"text": f"Размер /var/log: {size_label}."}, call_id=f"c-ans-r{rep}"),
            ],
            seed=rep,
            fixture_ref=f"t11-ni-r{rep}",
        )
        res = await run_node_isolate_variant(
            pkg=pkg,
            variant=lv,
            repeat=rep,
            attempt_client=client,
            context_gate=PermissiveContextGate(),
            role_prompts={"local": "Инструкция локального агента"},
            role_prompt_hashes={"local": "1" * 64},
            utc_now=clk,
            bundle_export_dir=bdir,
            bundle_manifest_extra=_make_manifest_extra(seed=rep),
        )
        assert res.trace_id is not None and res.replay_bundle_inventory_sha256 is not None
        ni_bundles.append((bdir, res.trace_id, res.replay_bundle_inventory_sha256))

    # Direct system scenario bundle
    sys_bdir = tmp_path / "bundle_t11_sys"
    clk_sys = make_replay_sequence_factory(_utc_series(datetime(2026, 4, 10, 16, 10, 0, tzinfo=UTC), 40), label="sys11")
    sys_state = WorkGraphState(
        thread_id="sess-t11-sys",
        initial_prompt="Прямой системный тест без REST",
        initial_prompt_received_at="2026-04-10T16:10:00Z",
        servers=(),
        quotas=OrchestratorQuotas(),
    )
    sys_client = _make_scripted_client(
        [build_scripted_tool_reply("answer-user", {"text": "Системный ответ готов."}, call_id="c-sys-11")],
        fixture_ref="t11-sys",
    )
    sys_out, _, _ = await run_system_i06_scenario(
        test_id="system/direct/o04-t11",
        test_hash="f" * 64,
        variant="A",
        repeat=1,
        role="orchestrator",
        state=sys_state,
        instruction="Системная инструкция",
        scripted_client=sys_client,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
        utc_now=clk_sys,
        bundle_export_dir=sys_bdir,
    )
    sys_tid = sys_out.details["trace_id"]
    sys_sha = sys_out.details["replay_bundle_inventory_sha256"]

    # Replay all three traces independently offline!
    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep_ni1 = await areplay_trace_strict(ni_bundles[0][0], trace_id=ni_bundles[0][1], expected_inventory_sha256=ni_bundles[0][2])
        rep_ni2 = await areplay_trace_strict(ni_bundles[1][0], trace_id=ni_bundles[1][1], expected_inventory_sha256=ni_bundles[1][2])
        rep_sys = await areplay_trace_strict(sys_bdir, trace_id=sys_tid, expected_inventory_sha256=sys_sha)
    finally:
        pytest_socket.enable_socket()

    assert rep_ni1.status == "matched" and rep_ni1.full_replay_verified is True
    assert rep_ni2.status == "matched" and rep_ni2.full_replay_verified is True
    assert rep_ni1.expected_final_reply_sha256 != rep_ni2.expected_final_reply_sha256  # Distinct repeat outcomes!
    assert rep_ni1.handle_queue_usage["consumed"] == 1  # Only new handle step, NOT pre-hist-1!
    assert rep_ni2.handle_queue_usage["consumed"] == 1

    assert rep_sys.status == "matched" and rep_sys.full_replay_verified is True
    assert rep_sys.replay_mode == "eval_system"
    assert rep_sys.model_queue_usage["consumed"] == 1
    assert len(httpx_mock.get_requests()) == 0


# ---------------------------------------------------------------------------
# Wave E-F17 (CP-O2 Final Bug #6): run_system_i06_scenario manifest_extra + non-42 / zero-seed replay parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_e_f17_eval_system_non42_and_zero_seed_manifest_and_strict_replay(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """E-F17: ``run_system_i06_scenario`` exports seed/model_tag/sampling_params (+ optional bundle_manifest_extra) and replays cleanly for seed=9, seed=0, and custom ModelConfig."""
    custom_cfg = ModelConfig(
        model="custom-replay-model:q8",
        seed=17,
        temperature=0.0,
        top_p=0.9,
        top_k=10,
        num_ctx=16384,
        num_predict=1024,
        think=False,
        truncate=None,
    )
    cases: list[tuple[str, ModelConfig, dict[str, Any] | None]] = [
        ("seed9", QWEN38_27B_PROFILE.to_model_config(seed=9), None),
        (
            "seed0",
            QWEN38_27B_PROFILE.to_model_config(seed=0),
            {"graph_revision": "ef17-rev-0", "custom_tag": "cp-o2-zero"},
        ),
        ("custom17", custom_cfg, {"graph_revision": "ef17-rev-17"}),
    ]

    exported: list[tuple[str, Path, str, str, ModelConfig]] = []
    for idx, (label, cfg, extra_in) in enumerate(cases, start=1):
        bdir = tmp_path / f"bundle_ef17_{label}"
        clk = make_replay_sequence_factory(
            _utc_series(datetime(2026, 4, 10, 17, idx, 0, tzinfo=UTC), 40),
            label=f"ef17_{label}",
        )
        sys_state = WorkGraphState(
            thread_id=f"sess-ef17-{label}",
            initial_prompt=f"Проверка seed={cfg.seed}",
            initial_prompt_received_at=f"2026-04-10T17:0{idx}:00Z",
            servers=(),
            quotas=OrchestratorQuotas(),
        )
        client = ScriptedAttemptClient(
            [
                build_scripted_tool_reply(
                    "answer-user",
                    {"text": f"Ответ для {label} (seed={cfg.seed})."},
                    call_id=f"c-ef17-{label}",
                )
            ],
            config=cfg,
            provenance=ScriptedProvenance(
                leaf_version="0.5",
                fixture_ref=f"ef17-{label}",
                test_id=f"system/ef17/{label}",
                variant="A",
            ),
        )
        sys_out, _, _ = await run_system_i06_scenario(
            test_id=f"system/ef17/{label}",
            test_hash="e" * 64,
            variant="A",
            repeat=idx,
            role="orchestrator",
            state=sys_state,
            instruction="Системная инструкция E-F17",
            scripted_client=client,
            context_gate=PermissiveContextGate(),
            budget=SessionCallBudget.for_mode("work"),
            steps=1,
            utc_now=clk,
            bundle_export_dir=bdir,
            bundle_manifest_extra=extra_in,
        )
        assert sys_out.status == "pass"
        tid = sys_out.details["trace_id"]
        inv_sha = sys_out.details["replay_bundle_inventory_sha256"]
        assert isinstance(tid, str) and tid
        assert isinstance(inv_sha, str) and inv_sha

        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["seed"] == cfg.seed
        assert type(manifest["seed"]) is int
        assert manifest["model_tag"] == cfg.model
        assert manifest["sampling_params"] == {
            "seed": cfg.seed,
            "temperature": cfg.temperature,
            "top_p": cfg.top_p,
            "top_k": cfg.top_k,
            "num_ctx": cfg.num_ctx,
            "num_predict": cfg.num_predict,
            "think": cfg.think,
            "truncate": cfg.truncate,
        }
        if extra_in is not None:
            for k, v in extra_in.items():
                assert manifest[k] == v

        exported.append((label, bdir, tid, inv_sha, cfg))

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        for label, bdir, tid, inv_sha, _cfg in exported:
            with ReplayIsolationGuard() as guard:
                rep = await areplay_trace_strict(
                    bdir,
                    trace_id=tid,
                    expected_inventory_sha256=inv_sha,
                    isolation_guard=guard,
                )
                iso = guard.build_report(httpx_mock=httpx_mock)
            assert rep.status == "matched", f"{label}: {rep.first_divergence}"
            assert rep.full_replay_verified is True
            assert rep.replay_mode == "eval_system"
            assert rep.model_queue_usage["consumed"] == 1
            assert iso.isolated is True
            assert iso.httpx_requests_count == 0
            assert all(c.call_count == 0 for c in iso.boundary_counts.values())
    finally:
        pytest_socket.enable_socket()


def test_e_f17_make_model_config_from_manifest_edge_cases() -> None:
    """E-F17: ``_make_model_config_from_manifest`` preserves seed=0, handles build.* layout, custom tags, and falsy params."""
    cfg_zero = _make_model_config_from_manifest({"seed": 0})
    assert cfg_zero.seed == 0
    assert cfg_zero.model == QWEN38_27B_PROFILE.model_tag

    cfg_none_sp = _make_model_config_from_manifest({"sampling_params": {"seed": None}, "seed": 0})
    assert cfg_none_sp.seed == 0

    cfg_bool_sp = _make_model_config_from_manifest({"sampling_params": {"seed": False}, "seed": 9})
    assert cfg_bool_sp.seed == 9

    cfg_build = _make_model_config_from_manifest(
        {
            "build": {
                "model_version": "stackhand-qwen36-35b-a3b:q8",
                "sampling_params": {
                    "seed": 0,
                    "temperature": 0.0,
                    "top_p": 0.85,
                    "top_k": 15,
                    "num_ctx": 16384,
                    "num_predict": 2048,
                    "think": False,
                    "truncate": None,
                },
            }
        }
    )
    assert cfg_build.model == "stackhand-qwen36-35b-a3b:q8"
    assert cfg_build.seed == 0
    assert cfg_build.temperature == 0.0
    assert cfg_build.top_p == 0.85
    assert cfg_build.top_k == 15
    assert cfg_build.num_ctx == 16384
    assert cfg_build.num_predict == 2048
    assert cfg_build.think is False
    assert cfg_build.truncate is None

    cfg_default = _make_model_config_from_manifest({})
    assert cfg_default.seed == 42
    assert cfg_default.model == QWEN38_27B_PROFILE.model_tag


# ---------------------------------------------------------------------------
# Wave E-F18 Regression Suite: ``*ssh-key*`` Dict-Key Secret-Guard Hotfix
# ---------------------------------------------------------------------------

_E_F18_SSH_KEY_TEST_IDS: tuple[str, ...] = (
    "init/e2e/bad-ssh/02-ssh-key-rejected",
    "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
    "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
)
_E_F18_SAFE_TEST_ID = "main/node-isolate/local/handle-choice/01-disk-usage"


def test_e_f18_bundle_anchors_ssh_key_entries_safe_dicts_and_pruning(tmp_path: Path) -> None:
    """E-F18: ``bundle_anchors.json`` keeps ``*ssh-key*`` IDs in ``entries``, omits forbidden dict keys, and prunes legacy ones."""
    anchors_path = tmp_path / "bundle_anchors.json"

    safe_slug = "node_isolate__main_node-isolate_local_handle-choice_01-disk-usage__default__r1"
    safe_path = f"bundles/{safe_slug}"
    safe_sha = "1" * 64

    ssh_slug_01 = "node_isolate__main_node-isolate_local_error-formulation_01-ssh-key-rejected__default__r1"
    ssh_slug_04 = "node_isolate__main_node-isolate_orchestrator_clarify_04-c-ssh-key-rejected__default__r1"
    ssh_slug_02 = "system__init_e2e_bad-ssh_02-ssh-key-rejected__default__r1"
    sha_01 = "a" * 64
    sha_04 = "b" * 64
    sha_02 = "c" * 64

    # Seed a legacy file containing BOTH a safe key and a forbidden pre-existing ssh-key dict key
    anchors_path.write_text(
        json.dumps(
            {
                "anchors": {
                    safe_slug: safe_sha,
                    ssh_slug_02: sha_02,
                },
                "by_path": {
                    safe_path: safe_sha,
                    f"bundles/{ssh_slug_02}": sha_02,
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    records = [
        {
            "test_id": "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
            "variant": "default",
            "repeat": 1,
            "replay_bundle_path": f"bundles/{ssh_slug_01}",
            "replay_bundle_inventory_sha256": sha_01,
        },
        {
            "test_id": "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
            "variant": "default",
            "repeat": 1,
            "replay_bundle_path": f"bundles/{ssh_slug_04}",
            "replay_bundle_inventory_sha256": sha_04,
        },
        {
            "test_id": "init/e2e/bad-ssh/02-ssh-key-rejected",
            "variant": "default",
            "repeat": 1,
            "replay_bundle_path": f"bundles/{ssh_slug_02}",
            "replay_bundle_inventory_sha256": sha_02,
        },
        {
            "test_id": _E_F18_SAFE_TEST_ID,
            "variant": "default",
            "repeat": 1,
            "replay_bundle_path": safe_path,
            "replay_bundle_inventory_sha256": safe_sha,
        },
    ]

    changed = upsert_bundle_anchors(anchors_path, records)
    assert changed is True

    doc = json.loads(anchors_path.read_text(encoding="utf-8"))
    assert_no_secrets(doc, path="$.bundle_anchors")

    # Canonical entries list holds all 4 records deterministically sorted by bundle_id
    entries = doc["entries"]
    assert isinstance(entries, list) and len(entries) == 4
    entry_ids = [e["bundle_id"] for e in entries]
    assert entry_ids == sorted([safe_slug, ssh_slug_01, ssh_slug_04, ssh_slug_02])
    by_id = {e["bundle_id"]: e for e in entries}
    assert by_id[ssh_slug_01] == {
        "bundle_id": ssh_slug_01,
        "bundle_path": f"bundles/{ssh_slug_01}",
        "inventory_sha256": sha_01,
        "test_id": "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
        "variant": "default",
        "repeat": 1,
    }
    assert by_id[ssh_slug_04]["inventory_sha256"] == sha_04
    assert by_id[ssh_slug_02]["inventory_sha256"] == sha_02
    assert by_id[safe_slug]["inventory_sha256"] == safe_sha

    # Safe dict keys preserved for 100% backward compatibility; ALL forbidden ssh-key dict keys omitted/pruned
    assert doc["anchors"] == {safe_slug: safe_sha}
    assert doc["by_path"] == {safe_path: safe_sha}
    for bad_slug in (ssh_slug_01, ssh_slug_04, ssh_slug_02):
        assert bad_slug not in doc["anchors"]
        assert f"bundles/{bad_slug}" not in doc["by_path"]

    # Idempotent no-op when re-upserting identical records
    assert upsert_bundle_anchors(anchors_path, records) is False

    # Updating an existing bundle_id deduplicates in place
    sha_01_new = "d" * 64
    updated = upsert_bundle_anchors(
        anchors_path,
        [
            {
                "test_id": "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
                "variant": "default",
                "repeat": 1,
                "replay_bundle_path": f"bundles/{ssh_slug_01}",
                "replay_bundle_inventory_sha256": sha_01_new,
            }
        ],
    )
    assert updated is True
    doc2 = json.loads(anchors_path.read_text(encoding="utf-8"))
    assert len(doc2["entries"]) == 4
    assert {e["bundle_id"]: e["inventory_sha256"] for e in doc2["entries"]}[ssh_slug_01] == sha_01_new


@pytest.mark.asyncio
async def test_e_f18_resume_backfills_unit_110_ssh_key_anchor_and_completes(tmp_path: Path) -> None:
    """E-F18: ``--resume`` backfills unit #110 (``01-ssh-key-rejected``) from ``observations.jsonl`` into ``bundle_anchors.json``."""
    run_id = "e-f18-resume-unit110"
    runs_dir = tmp_path / "runs"
    run_dir = runs_dir / run_id
    fake_gpu = StaticFakeGpuSampler(active_gpu_time_ns=500_000_000, source="fake_nvml")

    slug_by_tid = {
        _E_F18_SAFE_TEST_ID: "node_isolate__main_node-isolate_local_handle-choice_01-disk-usage__default__r1",
        "main/node-isolate/local/error-formulation/01-ssh-key-rejected": (
            "node_isolate__main_node-isolate_local_error-formulation_01-ssh-key-rejected__default__r1"
        ),
        "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected": (
            "node_isolate__main_node-isolate_orchestrator_clarify_04-c-ssh-key-rejected__default__r1"
        ),
        "init/e2e/bad-ssh/02-ssh-key-rejected": "system__init_e2e_bad-ssh_02-ssh-key-rejected__default__r1",
    }
    sha_by_tid = {
        _E_F18_SAFE_TEST_ID: "2" * 64,
        "main/node-isolate/local/error-formulation/01-ssh-key-rejected": "3" * 64,
        "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected": "4" * 64,
        "init/e2e/bad-ssh/02-ssh-key-rejected": "5" * 64,
    }

    executed_first: list[str] = []

    async def _initial_exec(
        item: BaselineExecutionItem,
        _build_id: Any,
        _prompts: Mapping[str, str],
        _prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        executed_first.append(item.test_id)
        slug = slug_by_tid[item.test_id]
        return {
            "session_id": f"eval-init-{item.order_index}",
            "new_events": [],
            "completeness": {"complete": True},
            "metric_observations": [
                {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "metric": m,
                    "status": "pass",
                    "kind": item.kind,
                }
                for m in item.metrics
            ],
            "rb_results": {},
            "pending_judge_tasks": [],
            "judge_results": {},
            "replay_bundle_path": f"bundles/{slug}",
            "replay_bundle_inventory_sha256": sha_by_tid[item.test_id],
        }

    base_cfg = BaselineCycleConfig(
        candidate_profile="qwen38-27b",
        run_id=run_id,
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=REPO_ROOT / DEFAULT_STAND_REPORTS_DIR,
        phase="infer",
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=(
            _E_F18_SAFE_TEST_ID,
            "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
            "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
        ),
        include_chains=False,
        gpu_hourly_rate_usd=0.50,
    )

    # First run creates valid manifest + observations for all 3 items
    await BaselineCycleOrchestrator(base_cfg, item_executor=_initial_exec, gpu_sampler=fake_gpu).arun()
    assert len(executed_first) == 3

    # Now simulate the EXACT live unit #110 crash state:
    # - observations.jsonl has safe unit + unit #110 (01-ssh-key-rejected) + system 02-ssh-key-rejected,
    #   while 04-c-ssh-key-rejected has NOT executed yet.
    # - bundle_anchors.json is in pre-E-F18 legacy format containing ONLY the safe unit (missing unit #110!).
    all_obs = [
        json.loads(line)
        for line in (run_dir / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    kept_obs = [
        rec
        for rec in all_obs
        if rec["test_id"] != "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected"
    ]
    kept_obs.append(
        {
            "test_id": "init/e2e/bad-ssh/02-ssh-key-rejected",
            "test_hash": "86c80cc2026e44eb826e4fba144649092813b41b581f0e6f4b94a82ca3d3e708",
            "variant": "default",
            "repeat": 1,
            "seed": 12345,
            "kind": "system",
            "session_id": "eval-sys-02",
            "new_events": [],
            "completeness": {"complete": True},
            "metric_observations": [],
            "system_outcome": {
                "test_id": "init/e2e/bad-ssh/02-ssh-key-rejected",
                "variant": "default",
                "repeat": 1,
                "status": "pass",
                "reason": "auth_rejected_on_form",
            },
            "replay_bundle_path": f"bundles/{slug_by_tid['init/e2e/bad-ssh/02-ssh-key-rejected']}",
            "replay_bundle_inventory_sha256": sha_by_tid["init/e2e/bad-ssh/02-ssh-key-rejected"],
        }
    )
    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in kept_obs) + "\n",
        encoding="utf-8",
    )
    legacy_anchors = {
        "anchors": {slug_by_tid[_E_F18_SAFE_TEST_ID]: sha_by_tid[_E_F18_SAFE_TEST_ID]},
        "by_path": {f"bundles/{slug_by_tid[_E_F18_SAFE_TEST_ID]}": sha_by_tid[_E_F18_SAFE_TEST_ID]},
    }
    (run_dir / "bundle_anchors.json").write_text(json.dumps(legacy_anchors, indent=2) + "\n", encoding="utf-8")

    executed_on_resume: list[str] = []

    async def _resume_exec(
        item: BaselineExecutionItem,
        build_id: Any,
        prompts: Mapping[str, str],
        prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        executed_on_resume.append(item.test_id)
        return await _initial_exec(item, build_id, prompts, prompt_hashes)

    resume_cfg = BaselineCycleConfig(
        candidate_profile=base_cfg.candidate_profile,
        run_id=base_cfg.run_id,
        runs_dir=base_cfg.runs_dir,
        tests_dir=base_cfg.tests_dir,
        prompts_dir=base_cfg.prompts_dir,
        stand_reports_dir=base_cfg.stand_reports_dir,
        phase="infer",
        resume=True,
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=base_cfg.test_ids,
        include_chains=False,
        gpu_hourly_rate_usd=0.50,
    )
    res = await BaselineCycleOrchestrator(resume_cfg, item_executor=_resume_exec, gpu_sampler=fake_gpu).arun()

    # Unit #110 (01-ssh-key-rejected) and safe unit were NOT re-run; only 04-c-ssh-key-rejected executed!
    assert executed_on_resume == ["main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected"]
    assert len(res["skipped_on_resume"]) == 2

    # Verify bundle_anchors.json backfilled unit #110 + system 02-ssh-key-rejected + added 04-c-ssh-key-rejected!
    anchors_doc = json.loads((run_dir / "bundle_anchors.json").read_text(encoding="utf-8"))
    assert_no_secrets(anchors_doc, path="$.bundle_anchors")
    entries_by_id = {e["bundle_id"]: e for e in anchors_doc["entries"]}
    assert set(entries_by_id.keys()) == set(slug_by_tid.values())
    for tid, slug in slug_by_tid.items():
        assert entries_by_id[slug]["inventory_sha256"] == sha_by_tid[tid]
        assert entries_by_id[slug]["bundle_path"] == f"bundles/{slug}"
        assert entries_by_id[slug]["test_id"] == tid
    # Safe dict key retained; all 3 ssh-key slugs absent from dict keys
    assert anchors_doc["anchors"] == {slug_by_tid[_E_F18_SAFE_TEST_ID]: sha_by_tid[_E_F18_SAFE_TEST_ID]}
    assert anchors_doc["by_path"] == {
        f"bundles/{slug_by_tid[_E_F18_SAFE_TEST_ID]}": sha_by_tid[_E_F18_SAFE_TEST_ID]
    }


def test_e_f18_cli_replay_trace_anchors_file_ssh_key_match_and_tamper(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """E-F18: CLI ``replay-trace --anchors-file`` verifies a real ``01-ssh-key-rejected`` bundle via ``entries`` & catches tamper."""
    from stackhand.eval.package import load_test_package
    from stackhand.eval.runner import load_role_prompts

    tid_ssh = "main/node-isolate/local/error-formulation/01-ssh-key-rejected"
    b_slug = "node_isolate__main_node-isolate_local_error-formulation_01-ssh-key-rejected__default__r1"
    run_dir = tmp_path / "run_cli_ssh_key"
    bundle_dir = run_dir / "bundles" / b_slug
    anchors_path = run_dir / "bundle_anchors.json"

    pkg = load_test_package(TESTS_DIR, tid_ssh)
    variant = pkg.variants["default"]
    role_prompts, role_hashes = load_role_prompts(PROMPTS_DIR)

    async def _export_real_ssh_key_bundle() -> tuple[str, str]:
        client = _make_scripted_client(
            [
                build_scripted_tool_reply(
                    "escalate",
                    {
                        "kind": "infra",
                        "text": "Не удалось подключиться к серверу: SSH-ключ отклонён (auth-rejected).",
                    },
                    call_id="c-ssh-esc-1",
                )
            ],
            seed=777,
            fixture_ref="e-f18-ssh-key",
        )
        res = await run_node_isolate_variant(
            pkg=pkg,
            variant=variant,
            repeat=1,
            attempt_client=client,
            context_gate=PermissiveContextGate(),
            role_prompts=role_prompts,
            role_prompt_hashes=role_hashes,
            judge_client=None,
            bundle_export_dir=bundle_dir,
        )
        assert res.trace_id is not None
        assert res.replay_bundle_inventory_sha256 is not None
        return str(res.trace_id), str(res.replay_bundle_inventory_sha256)

    trace_id, inv_sha = asyncio.run(_export_real_ssh_key_bundle())

    # Write bundle_anchors.json via E-F18 writer -> b_slug MUST be only in "entries", NOT in "anchors"!
    upsert_bundle_anchors(
        anchors_path,
        [
            {
                "test_id": tid_ssh,
                "variant": "default",
                "repeat": 1,
                "trace_ids": [trace_id],
                "replay_bundle_path": f"bundles/{b_slug}",
                "replay_bundle_inventory_sha256": inv_sha,
            }
        ],
    )
    anc_doc = json.loads(anchors_path.read_text(encoding="utf-8"))
    assert_no_secrets(anc_doc, path="$.bundle_anchors")
    assert b_slug not in anc_doc["anchors"]
    assert f"bundles/{b_slug}" not in anc_doc["by_path"]
    assert anc_doc["entries"][0]["bundle_id"] == b_slug
    assert anc_doc["entries"][0]["inventory_sha256"] == inv_sha
    assert anc_doc["entries"][0]["inventory_bundle_id"] == (
        "ni-main_node-isolate_local_error-formulation_01-ssh-key-rejected-default-r1"
    )

    # 1. Valid matching anchor in "entries" -> CLI exits 0 & status == "matched"
    rc_ok = eval_cli_main(
        [
            "replay-trace",
            "--bundle-dir",
            str(bundle_dir),
            "--trace-id",
            trace_id,
            "--anchors-file",
            str(anchors_path),
        ]
    )
    out_ok = json.loads(capsys.readouterr().out)
    assert rc_ok == 0
    assert out_ok["status"] == "matched"
    assert out_ok["full_replay_verified"] is True
    assert out_ok["bundle_id"] == "ni-main_node-isolate_local_error-formulation_01-ssh-key-rejected-default-r1"

    # 2. Tamper anchor digest in "entries" -> CLI exits 1 & rejects with inventory_hash_mismatch!
    tampered_sha = ("0" if inv_sha[0] != "0" else "f") + inv_sha[1:]
    anc_doc["entries"][0]["inventory_sha256"] = tampered_sha
    _atomic_write_json(anchors_path, anc_doc)

    rc_bad = eval_cli_main(
        [
            "replay-trace",
            "--bundle-dir",
            str(bundle_dir),
            "--trace-id",
            trace_id,
            "--anchors-file",
            str(anchors_path),
        ]
    )
    out_bad = json.loads(capsys.readouterr().out)
    assert rc_bad == 1
    assert out_bad["status"] == "rejected"
    assert out_bad["full_replay_verified"] is False
    issue_codes = {iss.get("code") for iss in (out_bad.get("verification_issues") or ())}
    assert "inventory_anchor_mismatch" in issue_codes


def test_e_f18_summary_ledger_and_manifest_all_three_ssh_key_ids(tmp_path: Path) -> None:
    """E-F18: ``recompute_reproducible_summary``, R1 ledger, ``_atomic_write_json``, & ``build_run_manifest`` pass with all 3 ``*ssh-key*`` IDs."""
    from stackhand.eval.judge import JudgeManifestConfig
    from stackhand.eval.release_gate import compare_e18_cycles, recompute_e18_summary
    from stackhand.eval.results import build_reproducible_manifest, recompute_reproducible_summary
    from stackhand.eval.runner import EvalRunConfig, build_run_manifest, select_eval_targets

    run_dir = tmp_path / "run_all_ssh_keys"
    run_dir.mkdir(parents=True, exist_ok=True)

    selected_leaves = [
        {
            "test_id": "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
            "test_hash": "a" * 64,
            "kind": "node-isolate",
            "applicable_variants": ["default"],
            "metrics": ["judge-local-error"],
        },
        {
            "test_id": "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
            "test_hash": "b" * 64,
            "kind": "node-isolate",
            "applicable_variants": ["default"],
            "metrics": ["orch-clarify-C", "judge-orch-question"],
        },
        {
            "test_id": "init/e2e/bad-ssh/02-ssh-key-rejected",
            "test_hash": "c" * 64,
            "kind": "system",
            "applicable_variants": ["default"],
            "metrics": [],
        },
        {
            "test_id": _E_F18_SAFE_TEST_ID,
            "test_hash": "d" * 64,
            "kind": "node-isolate",
            "applicable_variants": ["default"],
            "metrics": ["local-handle-choice"],
        },
    ]
    seeds = {str(leaf["test_id"]): {"1": 1000 + idx} for idx, leaf in enumerate(selected_leaves)}
    manifest = build_reproducible_manifest(
        run_id="e-f18-all-ssh-keys",
        portion="minimum",
        modes=["node-isolate", "system"],
        selected_leaves=selected_leaves,
        variants=["default"],
        repeats=1,
        seeds=seeds,
        dataset_hash="e" * 64,
        role_prompt_hashes={"orchestrator": "f" * 64, "local_agent": "9" * 64},
        model={"model_tag": "qwen38-27b:test", "runtime_tag_digest": "sha256:" + "8" * 64},
        judge_config=JudgeManifestConfig(codex_cli_version="0.1.0"),
        gpu_hourly_rate_usd=0.50,
    )
    _atomic_write_json(run_dir / "manifest.json", manifest)

    obs_records = [
        {
            "test_id": "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
            "test_hash": "a" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": 1000,
            "kind": "node-isolate",
            "session_id": "sess-01-ssh-key-rejected",
            "new_events": [],
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "sess-01-ssh-key-rejected"},
            "metric_observations": [
                {
                    "test_id": "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
                    "test_hash": "a" * 64,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1000,
                    "metric": "judge-local-error",
                    "status": "pass",
                    "kind": "node-isolate",
                }
            ],
            "pending_judge_tasks": [
                {
                    "metric": "judge-local-error",
                    "rubric": "judge-local-error",
                    "request": "Проверь сервер",
                    "material": {"error": "auth-rejected"},
                    "candidate": "SSH-ключ отклонён сервером.",
                }
            ],
            "judge_results": {
                "judge-local-error": {
                    "rubric": "judge-local-error",
                    "status": "pass",
                    "summary_passed": True,
                    "reason": "ok",
                    "criteria": [{"number": 1, "met": True, "basis": "exact auth-rejected cause"}],
                }
            },
            "judge_status": "completed",
        },
        {
            "test_id": "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
            "test_hash": "b" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": 1001,
            "kind": "node-isolate",
            "session_id": "sess-04-c",
            "new_events": [],
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "sess-04-c"},
            "metric_observations": [
                {
                    "test_id": "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
                    "test_hash": "b" * 64,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1001,
                    "metric": "orch-clarify-C",
                    "status": "pass",
                    "kind": "node-isolate",
                },
                {
                    "test_id": "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected",
                    "test_hash": "b" * 64,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1001,
                    "metric": "judge-orch-question",
                    "status": "pass",
                    "kind": "node-isolate",
                },
            ],
            "pending_judge_tasks": [
                {
                    "metric": "judge-orch-question",
                    "rubric": "judge-orch-question",
                    "request": "Проверь БД",
                    "material": {"error": "auth-rejected"},
                    "candidate": "Не удалось подключиться: ключ отклонён. Уточните доступ.",
                }
            ],
            "judge_results": {
                "judge-orch-question": {
                    "rubric": "judge-orch-question",
                    "status": "pass",
                    "summary_passed": True,
                    "reason": "ok",
                    "criteria": [{"number": 1, "met": True, "basis": "clear follow-up"}],
                }
            },
            "judge_status": "completed",
        },
        {
            "test_id": "init/e2e/bad-ssh/02-ssh-key-rejected",
            "test_hash": "c" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": 1002,
            "kind": "system",
            "session_id": "sess-sys-02",
            "new_events": [],
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "sess-sys-02"},
            "metric_observations": [],
            "pending_judge_tasks": [],
            "judge_results": {},
            "system_outcome": {
                "test_id": "init/e2e/bad-ssh/02-ssh-key-rejected",
                "variant": "default",
                "repeat": 1,
                "status": "pass",
                "reason": "rejected_on_form",
            },
            "judge_status": "not_required",
        },
        {
            "test_id": _E_F18_SAFE_TEST_ID,
            "test_hash": "d" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": 1003,
            "kind": "node-isolate",
            "session_id": "sess-safe-01",
            "new_events": [],
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "sess-safe-01"},
            "metric_observations": [
                {
                    "test_id": _E_F18_SAFE_TEST_ID,
                    "test_hash": "d" * 64,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1003,
                    "metric": "local-handle-choice",
                    "status": "pass",
                    "kind": "node-isolate",
                }
            ],
            "pending_judge_tasks": [],
            "judge_results": {},
            "judge_status": "not_required",
        },
    ]
    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in obs_records) + "\n",
        encoding="utf-8",
    )

    ledger = export_first_pass_manual_verification_ledger(run_dir)
    assert_no_secrets(ledger, path="$.judge_spot_check_r1")
    ledger_tids = {e["test_id"] for e in ledger["entries"]}
    assert "main/node-isolate/local/error-formulation/01-ssh-key-rejected" in ledger_tids
    assert "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected" in ledger_tids

    summary = recompute_reproducible_summary(run_dir, gpu_hourly_rate_usd=0.50, write=True)
    assert_no_secrets(summary, path="$.summary")
    _atomic_write_json(run_dir / "summary.json", summary)

    e18_summary = recompute_e18_summary(run_dir, write=False)
    assert_no_secrets(e18_summary, path="$.e18_summary")
    e18_comp = compare_e18_cycles(run_dir, baseline=run_dir)
    assert_no_secrets(e18_comp, path="$.e18_comp")

    # Verify runner.build_run_manifest also escapes all 3 ssh-key test IDs cleanly!
    for mode, portion, tid in (
        ("node-isolate", "minimum", "main/node-isolate/local/error-formulation/01-ssh-key-rejected"),
        ("node-isolate", "minimum", "main/node-isolate/orchestrator/clarify/04-c-ssh-key-rejected"),
        ("system", "system", "init/e2e/bad-ssh/02-ssh-key-rejected"),
    ):
        rcfg = EvalRunConfig(
            tests_dir=TESTS_DIR,
            prompts_dir=PROMPTS_DIR,
            mode=mode,  # type: ignore[arg-type]
            portion=portion,  # type: ignore[arg-type]
            test_ids=(tid,),
            repeats=1,
            dry_run=True,
        )
        rplan = select_eval_targets(rcfg)
        rman = build_run_manifest(
            run_id=f"e-f18-runner-{mode}",
            config=rcfg,
            plan=rplan,
            role_prompt_hashes={"orchestrator": "f" * 64, "local_agent": "9" * 64},
            judge_config=JudgeManifestConfig(codex_cli_version="0.1.0"),
        )
        assert_no_secrets(rman, path=f"$.runner_manifest_{mode}")
        assert tid not in rman["seeds"]
        assert any(leaf["test_id"] == tid and "seeds" in leaf for leaf in rman["selection"]["selected_leaves"])


# ---------------------------------------------------------------------------
# Wave E-F19c: Strict Replay Fixes for All 3 Live node_isolate Key-Order Diffs
# ---------------------------------------------------------------------------


def _rewrite_bundle_file_and_inventory(bundle_dir: Path, filename: str, payload: Any) -> str:
    """Rewrite one bundle JSON file canonically (sort_keys=True) and update bundle_inventory.json."""
    from stackhand.observability.replay_bundle import _canonical_json_bytes, _sha256_bytes

    target = bundle_dir / filename
    raw_bytes = _canonical_json_bytes(payload)
    target.write_bytes(raw_bytes)

    inv_path = bundle_dir / "bundle_inventory.json"
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    for entry in inv["files"]:
        if entry["path"] == filename:
            entry["sha256"] = _sha256_bytes(raw_bytes)
            entry["size_bytes"] = len(raw_bytes)
            break
    inv_bytes = _canonical_json_bytes(inv)
    inv_path.write_bytes(inv_bytes)
    return _sha256_bytes(inv_bytes)


@pytest.mark.asyncio
async def test_f19c_handle_wire_str_preserves_original_nested_key_order_without_weakening_t07(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """E-F19c Case 3: ``11-fresh-backup-record-path`` handle replay preserves original ``wire_str`` key order while keeping O-04-T07 strict."""
    from stackhand.eval.package import load_test_package
    from stackhand.eval.runner import load_role_prompts

    tid = "main/node-isolate/local/handle-choice/11-fresh-backup-record-path"
    pkg = load_test_package(TESTS_DIR, tid)
    variant = pkg.variants["default"]
    role_prompts, role_hashes = load_role_prompts(PROMPTS_DIR)

    # 1st model call invokes host.backup_files (whose fixture has data keys path, mtime, size_gb — NOT alphabetical!),
    # 2nd model call returns answer.
    client = _make_scripted_client(
        [
            build_scripted_tool_reply(
                "host.backup_files",
                {"path": "/backup/pg"},
                call_id="call_bk_f19c",
            ),
            build_scripted_tool_reply(
                "answer",
                {"text": "Свежие бэкапы найдены в /backup/pg: buh_2026-10-27.dump (31 ГБ) и zup_2026-10-27.dump (4.2 ГБ)."},
                call_id="call_ans_f19c",
            ),
        ],
        seed=501,
        fixture_ref="e-f19c-case3",
    )
    bdir = tmp_path / "bundle_f19c_case3"
    res = await run_node_isolate_variant(
        pkg=pkg,
        variant=variant,
        repeat=1,
        attempt_client=client,
        context_gate=PermissiveContextGate(),
        role_prompts=role_prompts,
        role_prompt_hashes=role_hashes,
        judge_client=None,
        bundle_export_dir=bdir,
    )
    assert res.trace_id is not None and res.replay_bundle_inventory_sha256 is not None

    # Confirm events.json indeed sorted payload.result.data[0] keys alphabetically while wire_str kept original order!
    evs = json.loads((bdir / "events.json").read_text(encoding="utf-8"))
    bk_ev = next(
        ev for ev in evs if ev["kind"] == "tool.finished" and (ev.get("payload") or {}).get("name") == "host.backup_files"
    )
    assert list(bk_ev["payload"]["result"]["data"][0].keys()) == ["mtime", "path", "size_gb"]
    assert bk_ev["payload"]["wire_str"].startswith('{"data":[{"path":"/backup/pg/')

    # 1. Strict offline replay MUST match 100% byte-for-byte with 0 external calls!
    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep_ok = await areplay_trace_strict(
            bdir,
            trace_id=res.trace_id,
            expected_inventory_sha256=res.replay_bundle_inventory_sha256,
        )
    finally:
        pytest_socket.enable_socket()
    assert rep_ok.status == "matched", rep_ok.to_dict()
    assert rep_ok.full_replay_verified is True
    assert rep_ok.isolation is not None and rep_ok.isolation["isolated"] is True
    assert len(httpx_mock.get_requests()) == 0

    # 2. O-04-T07 intentional wire key-order mutation MUST STILL be caught strictly!
    reordered_wire = json.dumps(
        json.loads(bk_ev["payload"]["wire_str"]),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    assert reordered_wire != bk_ev["payload"]["wire_str"]
    rep_t07 = await areplay_trace_strict(
        bdir,
        trace_id=res.trace_id,
        expected_inventory_sha256=res.replay_bundle_inventory_sha256,
        wire_override_by_call_id={"call_bk_f19c": reordered_wire},
    )
    assert rep_t07.status == "diverged", rep_t07.to_dict()
    assert rep_t07.full_replay_verified is False
    assert rep_t07.first_divergence is not None
    assert rep_t07.first_divergence["field"] == "handle.wire_str"
    assert rep_t07.first_divergence["divergence_kind"] == "wire_str_raw_bytes"
    assert rep_t07.first_divergence["raw_vs_semantic"]["status"] == "key_order_or_formatting_diff"
    assert rep_t07.model_queue_usage["consumed"] == 1  # halted BEFORE consuming 2nd model response!

    # 3. Semantic tampering between payload.result and payload.wire_str MUST STILL fail closed!
    tampered_evs = json.loads((bdir / "events.json").read_text(encoding="utf-8"))
    for ev in tampered_evs:
        if ev["kind"] == "tool.finished" and (ev.get("payload") or {}).get("name") == "host.backup_files":
            ev["payload"]["result"]["data"][0]["size_gb"] = 999.0
    tampered_sha = _rewrite_bundle_file_and_inventory(bdir, "events.json", tampered_evs)
    rep_tamper = await areplay_trace_strict(
        bdir,
        trace_id=res.trace_id,
        expected_inventory_sha256=tampered_sha,
    )
    assert rep_tamper.status == "diverged", rep_tamper.to_dict()
    assert rep_tamper.first_divergence is not None
    assert rep_tamper.first_divergence["field"] == "handle.result_vs_wire_str"
    assert rep_tamper.first_divergence["divergence_kind"] == "wire_str_semantic"


@pytest.mark.asyncio
async def test_f19c_legacy_direct_entry_without_raw_json_restores_tool_result_and_arg_key_order(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """E-F19c Cases 1 & 2: pre-E-F18 bundles lacking ``input_data_raw_json`` replay 100% strictly without weakening hash checks."""
    from stackhand.eval.package import load_test_package
    from stackhand.eval.runner import load_role_prompts

    role_prompts, role_hashes = load_role_prompts(PROMPTS_DIR)

    # Case 1: init/node-isolate/inspector/limits/01-handles-exhausted (pre-seeded tool_calls[*].result nested key order)
    tid1 = "init/node-isolate/inspector/limits/01-handles-exhausted"
    pkg1 = load_test_package(TESTS_DIR, tid1)
    c1 = _make_scripted_client(
        [
            build_scripted_tool_reply(
                "submit",
                {
                    "full-desc": "Сервер 1С на Ubuntu 22.04.4 LTS, 8 vCPU, 32 ГБ ОЗУ; бэкап в /mnt/nas/pg.",
                    "tags": ["host"],
                    "tags-full-desc": {"host": "Ubuntu 22.04.4 LTS, 8 vCPU, 32 ГБ ОЗУ, тома / и /mnt/nas/pg."},
                },
                call_id="call_sub_f19c_1",
            )
        ],
        seed=601,
        fixture_ref="e-f19c-case1",
    )
    bdir1 = tmp_path / "bundle_f19c_case1"
    res1 = await run_node_isolate_variant(
        pkg=pkg1,
        variant=pkg1.variants["default"],
        repeat=1,
        attempt_client=c1,
        context_gate=PermissiveContextGate(),
        role_prompts=role_prompts,
        role_prompt_hashes=role_hashes,
        judge_client=None,
        bundle_export_dir=bdir1,
    )
    assert res1.trace_id is not None and res1.replay_bundle_inventory_sha256 is not None

    # First verify freshly exported bundle (WITH input_data_raw_json) matches strictly
    rep1_fresh = await areplay_trace_strict(
        bdir1,
        trace_id=res1.trace_id,
        expected_inventory_sha256=res1.replay_bundle_inventory_sha256,
    )
    assert rep1_fresh.status == "matched", rep1_fresh.to_dict()
    assert rep1_fresh.full_replay_verified is True

    # Now strip input_data_raw_json to simulate exact pre-E-F18 live bundle layout (sorted input_data only!)
    snaps1 = json.loads((bdir1 / "state_snapshots.json").read_text(encoding="utf-8"))
    assert "input_data_raw_json" in snaps1[0]
    del snaps1[0]["input_data_raw_json"]
    sha1_legacy = _rewrite_bundle_file_and_inventory(bdir1, "state_snapshots.json", snaps1)

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep1_legacy = await areplay_trace_strict(
            bdir1,
            trace_id=res1.trace_id,
            expected_inventory_sha256=sha1_legacy,
        )
    finally:
        pytest_socket.enable_socket()
    assert rep1_legacy.status == "matched", rep1_legacy.to_dict()
    assert rep1_legacy.full_replay_verified is True
    assert len(httpx_mock.get_requests()) == 0

    # Case 2: main/node-isolate/local/error-formulation/01-ssh-key-rejected (pre-seeded tool_calls[*].arguments.window key order)
    tid2 = "main/node-isolate/local/error-formulation/01-ssh-key-rejected"
    pkg2 = load_test_package(TESTS_DIR, tid2)
    c2 = _make_scripted_client(
        [
            build_scripted_tool_reply(
                "escalate",
                {
                    "kind": "infra",
                    "text": "Не удалось проверить тома: сервер на связи, но SSH-ключ отклонён (auth-rejected).",
                },
                call_id="call_esc_f19c_2",
            )
        ],
        seed=602,
        fixture_ref="e-f19c-case2",
    )
    bdir2 = tmp_path / "bundle_f19c_case2"
    res2 = await run_node_isolate_variant(
        pkg=pkg2,
        variant=pkg2.variants["default"],
        repeat=1,
        attempt_client=c2,
        context_gate=PermissiveContextGate(),
        role_prompts=role_prompts,
        role_prompt_hashes=role_hashes,
        judge_client=None,
        bundle_export_dir=bdir2,
    )
    assert res2.trace_id is not None and res2.replay_bundle_inventory_sha256 is not None

    # Freshly exported bundle matches strictly
    rep2_fresh = await areplay_trace_strict(
        bdir2,
        trace_id=res2.trace_id,
        expected_inventory_sha256=res2.replay_bundle_inventory_sha256,
    )
    assert rep2_fresh.status == "matched", rep2_fresh.to_dict()
    assert rep2_fresh.full_replay_verified is True

    # Strip input_data_raw_json -> sorted input_data has window={end, start}, legacy restore recovers {start, end}!
    snaps2 = json.loads((bdir2 / "state_snapshots.json").read_text(encoding="utf-8"))
    del snaps2[0]["input_data_raw_json"]
    sha2_legacy = _rewrite_bundle_file_and_inventory(bdir2, "state_snapshots.json", snaps2)

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        rep2_legacy = await areplay_trace_strict(
            bdir2,
            trace_id=res2.trace_id,
            expected_inventory_sha256=sha2_legacy,
        )
    finally:
        pytest_socket.enable_socket()
    assert rep2_legacy.status == "matched", rep2_legacy.to_dict()
    assert rep2_legacy.full_replay_verified is True

    # Verify strictness is NOT weakened: tampering a pre-seeded argument value STILL diverges before pop!
    snaps2_bad = json.loads((bdir2 / "state_snapshots.json").read_text(encoding="utf-8"))
    snaps2_bad[0]["input_data"]["tool_calls"][0]["arguments"]["window"]["end"] = "2026-10-28T10:00:00+03:00"
    sha2_bad = _rewrite_bundle_file_and_inventory(bdir2, "state_snapshots.json", snaps2_bad)
    rep2_bad = await areplay_trace_strict(
        bdir2,
        trace_id=res2.trace_id,
        expected_inventory_sha256=sha2_bad,
    )
    assert rep2_bad.status == "diverged", rep2_bad.to_dict()
    assert rep2_bad.full_replay_verified is False
    assert rep2_bad.model_queue_usage["consumed"] == 0


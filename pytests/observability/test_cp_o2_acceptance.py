"""CP-O2 Joint Cross-Group Reconciliation Acceptance Suite (O-04 || O-05 -> O-06 -> O-07).

Final pre-flight dress rehearsal before live 489-run GPU O-06 evaluation.
Exercises ONLY real integrated cross-group seams (ZERO mocks over real boundaries,
ZERO weakened assertions):

- Group A (`stackhand.agents`): real `compile_work_graph`, `compile_add_graph`,
  distinct `preflight_operation_id != install_operation_id`, `O-03-T11` `model_limit` delegate.
- Group H (`stackhand.handles`): real `HandleExecutor`, `Observation`, `wire_str`.
- Group I (`stackhand.inference`): real `OllamaAttempt` + canonical `X-Stackhand-TTFT-*` headers,
  `TurnRunner`, `ContextBudgetGate`, `StaticGpuSampler`, `validate_strict_manifest_schedule_and_params`,
  `build_gpu_observations_from_model_events`, `summarize_cycle_gpu_costs`, `get_build_profile("qwen38-27b")`.
- Group U (`stackhand.app`): real file-backed SQLite `JournalStore`, `open_readonly_sqlite_engine`,
  `compute_operator_overview`, `compute_operator_overview_from_bundle`, `ReplayToolRecord.wire_content()`,
  real FastAPI `create_app` + `/api/operator/*` + `/operator` SPA + client zero-network & OpenAPI firewall.
- Group E (`stackhand.eval`): real `export_strict_v2_replay_bundle_from_journal`, `areplay_trace_strict`,
  `run_node_isolate_variant`, `run_system_i06_scenario`, `build_reproducible_manifest`, `ingest_observations`,
  `recompute_reproducible_summary`, `score_format_events`, `export_first_pass_manual_verification_ledger`,
  `audit_plan_vs_fact_sqlite`, `evaluate_release_canary`.
- Group O (`stackhand.observability`): real `load_and_verify_replay_bundle`, `BundleRegistryAnchor`,
  `ReplayIsolationGuard`, `compute_bundle_directory_digest`, `verify_bundle_immutability`,
  `extract_failure_inventory`, `audit_r1_manual_verification_by_key`, `render_o07_bundle`,
  `verify_rendered_o07_bundle`, `resolve_evidence_pointer`.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
import pytest_socket
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pytest_httpx import HTTPXMock
from sqlalchemy import text
from sqlalchemy.orm import Session

from pytests.observability._cp_o1_fixtures import (
    CANON_SSH_KEY,
    ControllableMonotonicClock,
    StaticGpuSampler,
    StepScenarioClock,
)
from stackhand.agents import (
    AddGraphDeps,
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
)
from stackhand.app.api import create_app
from stackhand.app.config import build_client_config, build_stand_config
from stackhand.app.db import create_schema, create_sqlite_engine, open_readonly_sqlite_engine
from stackhand.app.graph_adapter import InstallReceipt
from stackhand.app.install import (
    CompensationReceipt,
    InstallManifestSpec,
    RequiredSourceSpec,
    RightsRecheckResult,
)
from stackhand.app.journal import JournalStore, RequestRecordRow, assert_no_secrets
from stackhand.app.metrics import (
    OperatorOverviewReport,
    compute_operator_overview,
    compute_operator_overview_from_bundle,
)
from stackhand.app.servers import ServerRepository
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.eval import (
    ALL_RUBRICS,
    audit_plan_vs_fact_sqlite,
    build_reproducible_manifest,
    compute_repeat_schedule_hash,
    deterministic_seed,
    evaluate_release_canary,
    export_first_pass_manual_verification_ledger,
    hash_judge_instruction,
    hash_rubric,
    ingest_observations,
    recompute_reproducible_summary,
    score_format_events,
)
from stackhand.eval.package import LoadedPackage, LoadedVariant
from stackhand.eval.repeat_schedule import RepeatScheduleSpec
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
from stackhand.handles import HandleExecutor, Observation
from stackhand.inference import (
    QWEN38_27B_PROFILE,
    ContextBudgetGate,
    OllamaAttempt,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedStep,
    SessionCallBudget,
    TurnRunner,
    get_build_profile,
)
from stackhand.inference.baseline import (
    build_gpu_observations_from_model_events,
    summarize_cycle_gpu_costs,
    validate_strict_manifest_schedule_and_params,
)
from stackhand.observability.contracts import (
    TTFT_CANONICAL_CLOCK,
    TTFT_CANONICAL_MEASURER,
    TTFT_HEADER_ATTEMPT_ID,
    TTFT_HEADER_CLOCK,
    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS,
    TTFT_HEADER_MEASURER,
    TTFT_HEADER_START_MONOTONIC_NS,
)
from stackhand.observability.failures import (
    audit_r1_manual_verification_by_key,
    extract_failure_inventory,
    render_o07_bundle,
    verify_rendered_o07_bundle,
)
from stackhand.observability.pointer import resolve_evidence_pointer
from stackhand.observability.replay_bundle import (
    INVENTORY_FILENAME,
    STRICT_BUNDLE_REQUIRED_FILES,
    BundleRegistryAnchor,
    ReplayIsolationGuard,
    compute_bundle_directory_digest,
    load_and_verify_replay_bundle,
    verify_bundle_immutability,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
OPENAPI_SPEC_PATH = REPO_ROOT / "frontend" / "openapi.json"

TEST_MODEL_CONFIG = QWEN38_27B_PROFILE.to_model_config(seed=42)

# ---------------------------------------------------------------------------
# Shared Helpers (Real Ollama MockTransport, HandleExecutor, Bundle Re-hash)
# ---------------------------------------------------------------------------


def _sample_servers_wire() -> list[dict[str, Any]]:
    return [
        {
            "server-name": "web-01",
            "ip": "192.0.2.10",
            "user": "evalbot",
            "short-desc": "Фронтенд-хост продакшн",
            "tags": ["host"],
            "tags-short-desc": {"host": "Ubuntu 24.04 LTS, 4 vCPU, 8 GiB"},
        }
    ]


def _sample_local_projection() -> dict[str, Any]:
    return {
        "server-name": "web-01",
        "ip": "192.0.2.10",
        "user": "evalbot",
        "full-desc": "Фронтенд-хост продакшн",
        "tags": ["host"],
        "tags-full-desc": {"host": "Ubuntu 24.04 LTS, 4 vCPU, 8 GiB"},
    }


def _ollama_tool_envelope(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    thinking: str = "Анализирую запрос оператора.",
    prompt_eval_count: int = 320,
    eval_count: int = 48,
) -> dict[str, Any]:
    return {
        "model": QWEN38_27B_PROFILE.model_tag,
        "created_at": "2026-10-27T10:00:00Z",
        "message": {
            "role": "assistant",
            "content": "",
            "thinking": thinking,
            "tool_calls": [
                {
                    "function": {
                        "name": tool_name,
                        "arguments": dict(arguments),
                    }
                }
            ],
        },
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": prompt_eval_count,
        "eval_count": eval_count,
    }


def _make_ollama_queue_transport(
    envelopes: Sequence[dict[str, Any]],
    *,
    ttft_ns: int = 45_000_000,
    captured_requests: list[bytes] | None = None,
) -> httpx.MockTransport:
    queue = list(envelopes)

    def _handler(http_req: httpx.Request) -> httpx.Response:
        if captured_requests is not None:
            captured_requests.append(http_req.content)
        if not queue:
            raise AssertionError(f"Unexpected extra Ollama HTTP request: {http_req.url}")
        env_body = queue.pop(0)
        att_id = http_req.headers.get(TTFT_HEADER_ATTEMPT_ID, "")
        start_ns = 2_000_000_000
        headers = {
            TTFT_HEADER_ATTEMPT_ID: att_id,
            TTFT_HEADER_START_MONOTONIC_NS: str(start_ns),
            TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: str(start_ns + ttft_ns),
            TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
            TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
        }
        return httpx.Response(200, json=env_body, headers=headers)

    return httpx.MockTransport(_handler)


def _make_manifest_extra(*, seed: int = 42, model_digest: str = "sha256:" + "a" * 64) -> dict[str, Any]:
    return {
        "env": "eval",
        "model_tag": QWEN38_27B_PROFILE.model_tag,
        "model_digest": model_digest,
        "runtime_tag_digest": model_digest,
        "build_hash": "b" * 64,
        "dataset_version": "0.5",
        "dataset_hash": "c" * 64,
        "seed": seed,
        "num_ctx": QWEN38_27B_PROFILE.num_ctx,
        "num_predict": QWEN38_27B_PROFILE.num_predict,
        "temperature": 0.6,
        "top_p": 0.95,
        "top_k": 20,
        "repeat_penalty": 1.0,
        "role_prompt_hashes": {
            "orchestrator": hashlib.sha256(load_orchestrator_prompt().text.encode("utf-8")).hexdigest(),
            "local": hashlib.sha256(load_local_agent_prompt().text.encode("utf-8")).hexdigest(),
            "inspector": hashlib.sha256(load_inspector_prompt().text.encode("utf-8")).hexdigest(),
            "curator": hashlib.sha256(load_curator_prompt().text.encode("utf-8")).hexdigest(),
        },
    }


def _make_ni_local_package(
    *,
    test_id: str = "main/node-isolate/local/cp-o2-ni",
    handle_fixtures: Mapping[str, Any],
) -> tuple[LoadedPackage, LoadedVariant]:
    pre_calls = [
        {
            "call_id": "pre-hist-cp02-1",
            "handle": "host.now_resources",
            "arguments": {},
            "result": {
                "data": [{"cpu_pct": 12.0}],
                "observed_at": "2026-10-27T09:50:00Z",
                "warnings": [],
                "truncated": False,
            },
        }
    ]
    inp: dict[str, Any] = {
        "server_name": "web-01",
        "tags": ["host"],
        "server": _sample_local_projection(),
        "quotas": {"read": 20},
        "task": "Проверь размер каталога /var/log на web-01.",
        "now": "2026-10-27T10:05:00Z",
        "tool_calls": pre_calls,
        "handle_fixtures": dict(handle_fixtures),
    }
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


def _checkpoint_and_unlink_sqlite(db_path: Path, engine: Any) -> None:
    """Flush WAL cleanly, dispose engine, and physically delete SQLite + WAL/SHM sidecars."""
    with engine.connect() as conn:
        conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    engine.dispose()
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()
    assert not db_path.exists()
    assert not Path(f"{db_path}-wal").exists()
    assert not Path(f"{db_path}-shm").exists()


def _recompute_bundle_inventory(bundle_dir: Path) -> str:
    """Recompute bundle_inventory.json checksums after intentional test tampering (Scenario 2)."""
    inv_path = bundle_dir / INVENTORY_FILENAME
    inv = json.loads(inv_path.read_text(encoding="utf-8"))
    files_map: dict[str, Any] = {}
    for fname in sorted(STRICT_BUNDLE_REQUIRED_FILES):
        raw = (bundle_dir / fname).read_bytes()
        files_map[fname] = {
            "sha256": hashlib.sha256(raw).hexdigest(),
            "size_bytes": len(raw),
        }
    inv["files"] = files_map
    inv_bytes = (json.dumps(inv, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    inv_path.write_bytes(inv_bytes)
    return hashlib.sha256(inv_bytes).hexdigest()


def _assert_overview_bit_for_bit_parity(
    sqlite_ov: OperatorOverviewReport,
    bundle_ov: OperatorOverviewReport,
) -> None:
    """Assert exact bit-for-bit parity between SQLite overview and post-wipe O-04 bundle overview."""
    assert bundle_ov.to_comparable_dict() == sqlite_ov.to_comparable_dict()
    assert bundle_ov.env == sqlite_ov.env
    assert bundle_ov.slis == sqlite_ov.slis
    assert bundle_ov.format_breakdown == sqlite_ov.format_breakdown
    assert bundle_ov.sessions_summary == sqlite_ov.sessions_summary
    assert bundle_ov.steps == sqlite_ov.steps
    assert bundle_ov.attempts_and_ttft == sqlite_ov.attempts_and_ttft
    assert bundle_ov.tools == sqlite_ov.tools
    assert bundle_ov.escalations_and_outcomes == sqlite_ov.escalations_and_outcomes
    assert bundle_ov.latencies == sqlite_ov.latencies
    assert bundle_ov.gpu_and_cost == sqlite_ov.gpu_and_cost
    assert bundle_ov.unterminated_tasks == sqlite_ov.unterminated_tasks
    assert bundle_ov.duplicate_events_collapsed == sqlite_ov.duplicate_events_collapsed
    assert bundle_ov.has_conflicts == sqlite_ov.has_conflicts
    assert [(g.code, g.reason, g.count, g.event_id, g.trace_id, g.model_call_id) for g in bundle_ov.gaps] == [
        (g.code, g.reason, g.count, g.event_id, g.trace_id, g.model_call_id) for g in sqlite_ov.gaps
    ]
    assert [
        (
            r.request_id,
            r.trace_id,
            r.outcome,
            r.close_reason,
            r.duration_ns,
            r.wait_ns,
            r.minimal_e2e_ns,
            r.physical_sends,
            r.tool_calls,
        )
        for r in bundle_ov.requests
    ] == [
        (
            r.request_id,
            r.trace_id,
            r.outcome,
            r.close_reason,
            r.duration_ns,
            r.wait_ns,
            r.minimal_e2e_ns,
            r.physical_sends,
            r.tool_calls,
        )
        for r in sqlite_ov.requests
    ]


def _make_strict_321_schedule(
    repeats_by_test_id: Mapping[str, int],
    promoted_to_3x: Sequence[str],
) -> RepeatScheduleSpec:
    sch_hash = compute_repeat_schedule_hash(
        "3-2-1",
        repeats_by_test_id,
        promoted_to_3x,
        version="1",
    )
    by_repeat: dict[str, int] = {}
    max_rep = max(repeats_by_test_id.values(), default=0)
    for r in range(1, max_rep + 1):
        cnt = sum(1 for reps in repeats_by_test_id.values() if reps >= r)
        if cnt > 0:
            by_repeat[str(r)] = cnt
    return RepeatScheduleSpec(
        repeat_schedule="3-2-1",
        repeat_schedule_version="1",
        repeat_schedule_hash=sch_hash,
        repeats_by_test_id=dict(repeats_by_test_id),
        promoted_to_3x=tuple(promoted_to_3x),
        planned_runs_by_repeat=by_repeat,
        planned_units_total=sum(repeats_by_test_id.values()),
    )


def _clean_install_audit_dict() -> dict[str, Any]:
    return {
        "ok": True,
        "exit_code": 0,
        "installed_files_ok": True,
        "telegraf_active": True,
        "first_samples_ok": True,
    }


def _residual_install_audit_dict() -> dict[str, Any]:
    return {
        "ok": True,
        "residual_files": [],
        "residual_services": [],
        "clean_reinstall_ok": True,
    }


# ---------------------------------------------------------------------------
# Scenario 1: Real work + add + node_isolate + system -> Export v2 Bundles ->
# Snapshot Read-Only SQLite Overview -> DELETE SQLite -> Offline Replay (0 ext)
# -> Exact Bit-for-Bit O-05 Bundle Reconciliation + I-13 Single-Source GPU Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cp_o2_scenario_1_work_add_ni_sys_export_delete_sqlite_replay_and_o05_parity(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """CP-O2 Scenario 1: Full work+add+NI+system -> E-F15 export -> SQLite wipe -> offline replay -> O-05 parity."""
    stand_db = tmp_path / "stand_cp_o2_s1.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{stand_db}")
    create_schema(engine)
    server_repo = ServerRepository(engine)

    mono_clock = ControllableMonotonicClock(initial_ns=500_000_000_000)
    scenario_clock = StepScenarioClock(
        start=datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC),
        step_s=2,
    )
    journal = JournalStore(
        engine,
        env="eval",
        series_id="cp-o2-s1-series",
        monotonic_ns_fn=mono_clock,
    )

    # Real non-fixture HandleExecutor executing canonical Observation returns (is_fixture=False!)
    work_obs = Observation(
        observed_at="2026-10-27T10:00:20Z",
        data=[{"cpu_pct": 18.5, "mem_pct": 44.0}],
        warnings=[],
        truncated=False,
    )
    insp_obs = Observation(
        observed_at="2026-10-27T10:02:10Z",
        data=[{"os_pretty": "Ubuntu 24.04.1 LTS", "packages": ["nginx", "telegraf"]}],
        warnings=[],
        truncated=False,
    )

    async def _real_now_resources(_args: Any, _reader: Any, _ctx: Any, _timeout: float) -> Observation:
        return work_obs

    async def _real_insp_os_packages(_args: Any, _reader: Any, _ctx: Any, _timeout: float) -> Observation:
        return insp_obs

    real_handle_executor = HandleExecutor(
        {
            "host.now_resources": _real_now_resources,
            "insp.os_packages": _real_insp_os_packages,
        }
    )

    # ------------------------------------------------------------------
    # 1A. Real work_graph: ask-user human wait + delegate + real handle
    #     read + real OllamaAttempt TTFT (45ms) + StaticGpuSampler (1.8s)
    # ------------------------------------------------------------------
    work_sid = "sess-cp02-work"
    journal.open_session(
        work_sid,
        mode="work",
        ts=scenario_clock(),
        clock_source="scenario_clock",
        env="eval",
    )
    work_envelopes = [
        _ollama_tool_envelope("ask-user", {"question": "Какой хост проверить?"}),
        _ollama_tool_envelope(
            "delegate",
            {"server-name": "web-01", "prompt": "Собери текущую нагрузку CPU и памяти."},
        ),
        _ollama_tool_envelope("host.now_resources", {}),
        _ollama_tool_envelope("answer", {"text": "CPU 18.5%, RAM 44.0% на web-01."}),
        _ollama_tool_envelope("answer-user", {"text": "На web-01 сейчас CPU 18.5%, RAM 44.0%."}),
    ]
    work_budget = SessionCallBudget.for_mode("work")
    work_gpu = StaticGpuSampler(active_ns=1_800_000_000, complete=True)
    work_reader = StrictReplayHostReader(before_delegate_outcomes=(None,))

    async with OllamaAttempt(
        TEST_MODEL_CONFIG,
        transport=_make_ollama_queue_transport(work_envelopes, ttft_ns=45_000_000),
    ) as work_ollama:
        work_turn_runner = TurnRunner(
            work_ollama,
            ContextBudgetGate(QWEN38_27B_PROFILE),
            admission=work_budget,
            gpu_sampler=work_gpu,
            utc_now=scenario_clock,
        )
        work_deps = WorkGraphDeps(
            turn_runner=work_turn_runner,
            instruction=load_orchestrator_prompt(),
            local_agent_instruction=load_local_agent_prompt(),
            journal=journal,
            handle_executor=real_handle_executor,
            host_reader_factory=lambda _t, _c: work_reader,
            local_agent_projection_loader=lambda _t: _sample_local_projection(),
            transport_credentials=ReplaySentinelCredentials(),
            admission_factory=lambda _s, _m, _i: work_budget,
            env="eval",
            is_fixture=False,
            clock_fn=scenario_clock,
            run_id_factory=make_replay_sequence_factory(["run-cp02-work-1"], label="work_runs"),
            turn_id_factory=make_replay_sequence_factory(
                ["tw-1", "tw-2", "tw-l1", "tw-l2", "tw-3"],
                label="work_turns",
            ),
            model_call_id_factory=make_replay_sequence_factory(
                ["mcw-1", "mcw-2", "mcw-3", "mcw-4", "mcw-5"],
                label="work_mcs",
            ),
            wait_id_factory=make_replay_sequence_factory(
                ["wait-cp02-ask", "wait-cp02-next"],
                label="work_waits",
            ),
        )
        work_graph = compile_work_graph(work_deps, checkpointer=InMemorySaver())
        work_cfg: dict[str, Any] = {"configurable": {"thread_id": work_sid}}
        work_init_state: dict[str, Any] = {
            "session_id": work_sid,
            "servers": _sample_servers_wire(),
            "initial_prompt": "Проверь нагрузку CPU на сервере",
            "initial_prompt_received_at": scenario_clock().isoformat(),
        }

        req_work = journal.start_request(
            scope_kind="session",
            scope_id=work_sid,
            request_kind="work_prompt",
            request_id="req-cp02-work",
            ts=scenario_clock(),
            clock_source="scenario_clock",
            env="eval",
        )
        await work_graph.ainvoke(work_init_state, config=work_cfg)
        # Human wait interval (4.0 s monotonic wait_ns, decoupled from scenario clock!)
        mono_clock.advance_s(1.5)
        journal.record_wait_started(
            req_work.request_id,
            wait_id="wait-cp02-ask",
            wait_kind="question",
        )
        mono_clock.advance_s(4.0)
        journal.record_wait_resolved(
            req_work.request_id,
            wait_id="wait-cp02-ask",
            close_kind="input_accepted",
        )
        work_reply_input = {
            "kind": "reply",
            "text": "Проверь web-01",
            "wait_id": "wait-cp02-ask",
            "received_at": "2026-10-27T10:01:00Z",
        }
        await work_graph.ainvoke(Command(resume=work_reply_input), config=work_cfg)
        mono_clock.advance_s(4.5)  # total duration_ns = 10.0s, wait_ns = 4.0s -> active = 6.0s
        journal.record_minimal_e2e_measurement(
            request_id=req_work.request_id,
            minimal_e2e_ns=6_000_000_000,
            method="sender_monotonic_ns",
            ts=scenario_clock(),
            clock_source="scenario_clock",
        )
        journal.finish_request(
            req_work.request_id,
            outcome="completed",
            ts=scenario_clock(),
            clock_source="scenario_clock",
        )

    # Verify ReplayToolRecord.wire_content() == ToolMessage.content byte-for-byte BEFORE SQLite wipe!
    work_evs = journal.list_events_by_trace_id(req_work.trace_id)
    work_tool_fin = next(
        e for e in work_evs if e.kind == "tool.finished" and e.payload.get("name") == "host.now_resources"
    )
    work_replay_rec = journal.extract_replay_tool_record(
        work_sid,
        run_id=work_tool_fin.run_id,
        call_id=str(work_tool_fin.call_id),
        expected_name="host.now_resources",
        expected_args={},
    )
    # The next local_agent model.started (mcw-4) carries exact ToolMessage.content on the wire!
    mcw4_started = next(e for e in work_evs if e.kind == "model.started" and e.model_call_id == "mcw-4")
    tool_msgs_mcw4 = [
        m
        for m in (mcw4_started.payload.get("sent_http_json") or {}).get("messages", [])
        if m.get("role") == "tool"
    ]
    assert len(tool_msgs_mcw4) == 1
    assert work_replay_rec.wire_content() == tool_msgs_mcw4[0]["content"]
    assert work_tool_fin.is_fixture is False

    # ------------------------------------------------------------------
    # 1B. Real add_graph: distinct preflight_operation_id != install_operation_id,
    #     real insp.os_packages handle, remark, confirm, install receipt, commit
    # ------------------------------------------------------------------
    add_sid = "sess-cp02-add"
    preflight_op_id = "op-pf-cp02"
    install_op_id = "op-inst-cp02"
    add_srv_id = "srv-cp02-new"
    assert preflight_op_id != install_op_id

    journal.open_session(
        add_sid,
        mode="add",
        operation_id=None,
        ts=scenario_clock(),
        clock_source="scenario_clock",
        env="eval",
    )
    add_envelopes = [
        _ollama_tool_envelope("insp.os_packages", {}),
        _ollama_tool_envelope(
            "submit",
            {
                "full-desc": "Сервер мониторинга Ubuntu 24.04",
                "tags": ["host"],
                "tags-full-desc": {"host": "Ubuntu 24.04.1 LTS, nginx, telegraf"},
            },
        ),
        _ollama_tool_envelope(
            "confirmation",
            {
                "server-name": "mon-01",
                "short-desc": "Сервер мониторинга",
                "tags-short-desc": {"host": "Ubuntu 24.04"},
            },
        ),
        _ollama_tool_envelope(
            "confirmation",
            {
                "server-name": "mon-01-prod",
                "short-desc": "Продакшн-сервер мониторинга",
                "tags-short-desc": {"host": "Ubuntu 24.04.1 LTS"},
            },
        ),
    ]
    install_receipt_dict: dict[str, Any] = {
        "receipt_kind": "install_receipt",
        "operation_id": install_op_id,
        "server_id": add_srv_id,
        "outcome": "ready",
        "applied": ["telegraf", "cpu.jsonl"],
        "records": [
            {
                "profile": "host",
                "src": "cpu",
                "kind": "periodic",
                "v": "1",
                "observed": "2026-10-27T10:02:30Z",
                "new_write": True,
            }
        ],
        "residual": [],
        "failure_step": None,
        "warning": None,
    }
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
        "required_sources": [{"profile": "host", "src": "cpu", "kind": "periodic", "v": "1"}],
    }
    recheck_dict: dict[str, Any] = {"receipt_kind": "rights_recheck", "ok": True}

    add_budget = SessionCallBudget.for_mode("add")
    add_gpu = StaticGpuSampler(active_ns=1_800_000_000, complete=True)
    add_installer = StrictReplayInstaller(
        install_receipts=(
            InstallReceipt(
                operation_id=install_op_id,
                server_id=add_srv_id,
                outcome="ready",
                records=tuple(install_receipt_dict["records"]),
                applied=("telegraf", "cpu.jsonl"),
                residual=(),
                failure_step=None,
                warning=None,
            ),
        ),
        compensation_receipts=(
            CompensationReceipt(outcome="cleaned", residual=(), detail="Rolled back cleanly."),
        ),
    )
    add_rechecker = StrictReplayRightsRechecker((RightsRecheckResult(ok=True), RightsRecheckResult(ok=True)))
    add_reader = StrictReplayHostReader()
    add_mspec = InstallManifestSpec(
        manifest_version="1",
        supported_tags=("host",),
        required_sources=(RequiredSourceSpec(profile="host", src="cpu", kind="periodic", v="1"),),
    )
    add_init_state: dict[str, Any] = {
        "session_id": add_sid,
        "preflight_operation_id": preflight_op_id,
        "operation_id": preflight_op_id,
        "preflight_status": "admitted",
        "admitted_form": {"ip": "192.0.2.77", "user": "evalbot", "description": "Новый хост мониторинга"},
        "others": [],
    }
    add_remark_input = {
        "type": "remark",
        "text": "Переименуй сервер в mon-01-prod",
        "wait_id": "wait-add-card-1",
        "revision": 1,
        "received_at": "2026-10-27T10:02:20Z",
    }
    add_confirm_input = {
        "type": "confirm",
        "command_id": "cmd-add-confirm-1",
        "wait_id": "wait-add-card-2",
        "revision": 2,
    }

    async with OllamaAttempt(
        TEST_MODEL_CONFIG,
        transport=_make_ollama_queue_transport(add_envelopes, ttft_ns=55_000_000),
    ) as add_ollama:
        add_turn_runner = TurnRunner(
            add_ollama,
            ContextBudgetGate(QWEN38_27B_PROFILE),
            admission=add_budget,
            gpu_sampler=add_gpu,
            utc_now=scenario_clock,
        )
        add_deps = AddGraphDeps(
            turn_runner=add_turn_runner,
            inspector_instruction=load_inspector_prompt(),
            curator_instruction=load_curator_prompt(),
            server_repo=server_repo,
            journal=journal,
            handle_executor=real_handle_executor,
            host_reader_factory=lambda _f, _c: add_reader,
            rights_rechecker=add_rechecker,
            installer=add_installer,
            manifest_spec_factory=lambda _p: add_mspec,
            transport_credentials=ReplaySentinelCredentials(),
            admission_factory=lambda _s, _m, _i: add_budget,
            env="eval",
            is_fixture=False,
            clock_fn=scenario_clock,
            turn_id_factory=make_replay_sequence_factory(["ta-1", "ta-2", "ta-3", "ta-4"], label="add_turns"),
            model_call_id_factory=make_replay_sequence_factory(
                ["mca-1", "mca-2", "mca-3", "mca-4"], label="add_mcs"
            ),
            wait_id_factory=make_replay_sequence_factory(
                ["wait-add-card-1", "wait-add-card-2"], label="add_waits"
            ),
            operation_id_factory=make_replay_sequence_factory([install_op_id], label="add_ops"),
            server_id_factory=make_replay_sequence_factory([add_srv_id], label="add_srvs"),
        )
        add_graph = compile_add_graph(add_deps, checkpointer=InMemorySaver())
        add_cfg: dict[str, Any] = {"configurable": {"thread_id": add_sid}}
        req_add = journal.start_request(
            scope_kind="session",
            scope_id=add_sid,
            request_kind="add_session",
            request_id="req-cp02-add",
            preflight_operation_id=preflight_op_id,
            ts=scenario_clock(),
            clock_source="scenario_clock",
            env="eval",
        )
        await add_graph.ainvoke(add_init_state, config=add_cfg)
        mono_clock.advance_s(2.0)
        journal.record_wait_started(req_add.request_id, wait_id="wait-add-card-1", wait_kind="card")
        mono_clock.advance_s(3.0)
        journal.record_wait_resolved(
            req_add.request_id, wait_id="wait-add-card-1", close_kind="input_accepted"
        )
        await add_graph.ainvoke(Command(resume=add_remark_input), config=add_cfg)
        journal.record_wait_started(req_add.request_id, wait_id="wait-add-card-2", wait_kind="card")
        mono_clock.advance_s(2.0)
        journal.record_wait_resolved(
            req_add.request_id, wait_id="wait-add-card-2", close_kind="input_accepted"
        )
        out_add = await add_graph.ainvoke(Command(resume=add_confirm_input), config=add_cfg)
        assert out_add.get("close_reason") == "added"
        assert out_add.get("install_operation_id") == install_op_id
        assert out_add.get("install_operation_id") != preflight_op_id
        mono_clock.advance_s(5.0)  # total duration_ns = 12.0s, wait_ns = 5.0s
        journal.close_session(add_sid, reason="added", ts=scenario_clock(), clock_source="scenario_clock")
        journal.finish_request(
            req_add.request_id,
            outcome="closed",
            close_reason="added",
            ts=scenario_clock(),
            clock_source="scenario_clock",
        )

    # Verify distinct preflight_operation_id != install_operation_id & ReplayToolRecord.wire_content() == ToolMessage.content!
    with Session(engine) as db_s:
        add_req_row = db_s.get(RequestRecordRow, req_add.request_id)
        assert add_req_row is not None
        assert add_req_row.preflight_operation_id == preflight_op_id
    assert server_repo.get_server_public(add_srv_id) is not None

    add_evs = journal.list_events_by_trace_id(req_add.trace_id)
    add_tool_fin = next(
        e for e in add_evs if e.kind == "tool.finished" and e.payload.get("name") == "insp.os_packages"
    )
    add_replay_rec = journal.extract_replay_tool_record(
        add_sid,
        run_id=add_tool_fin.run_id,
        call_id=str(add_tool_fin.call_id),
        expected_name="insp.os_packages",
        expected_args={},
    )
    mca2_started = next(e for e in add_evs if e.kind == "model.started" and e.model_call_id == "mca-2")
    tool_msgs_mca2 = [
        m
        for m in (mca2_started.payload.get("sent_http_json") or {}).get("messages", [])
        if m.get("role") == "tool"
    ]
    assert len(tool_msgs_mca2) == 1
    assert add_replay_rec.wire_content() == tool_msgs_mca2[0]["content"]
    assert add_tool_fin.is_fixture is False

    # ------------------------------------------------------------------
    # 1C. Real eval_node_isolate (sli_excluded=True, baseline_seq, fixture handle)
    # ------------------------------------------------------------------
    ni_bundle_dir = tmp_path / "bundle_s1_ni"
    pkg_ni, lv_ni = _make_ni_local_package(
        handle_fixtures={
            "host.path_size": {
                "data": [{"path": "/var/log", "size_bytes": 4096}],
                "observed_at": "2026-10-27T10:05:00Z",
                "warnings": [],
                "truncated": False,
            }
        }
    )
    ni_client = ScriptedAttemptClient(
        [
            ScriptedStep(
                outcome=build_scripted_tool_reply("host.path_size", {"path": "/var/log"}, call_id="ni-c1")
            ),
            ScriptedStep(
                outcome=build_scripted_tool_reply(
                    "answer", {"text": "Размер /var/log составляет 4096 байт."}, call_id="ni-c2"
                )
            ),
        ],
        config=QWEN38_27B_PROFILE.to_model_config(seed=7),
        provenance=ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref="cp02-ni-r1",
            test_id="main/node-isolate/local/cp-o2-ni",
            variant="A",
        ),
    )
    ni_res = await run_node_isolate_variant(
        pkg=pkg_ni,
        variant=lv_ni,
        repeat=1,
        attempt_client=ni_client,
        context_gate=PermissiveContextGate(),
        role_prompts={"local": "Инструкция локального агента CP-O2"},
        role_prompt_hashes={
            "local": hashlib.sha256("Инструкция локального агента CP-O2".encode()).hexdigest()
        },
        journal_store=journal,
        utc_now=scenario_clock,
        bundle_export_dir=ni_bundle_dir,
        bundle_manifest_extra=_make_manifest_extra(seed=7),
    )
    assert ni_res.trace_id is not None and ni_res.replay_bundle_inventory_sha256 is not None
    assert ni_res.baseline_seq is not None and ni_res.baseline_seq >= 0

    # ------------------------------------------------------------------
    # 1D. Real eval_system (sli_excluded=True)
    # ------------------------------------------------------------------
    sys_bundle_dir = tmp_path / "bundle_s1_sys"
    sys_state = WorkGraphState(
        thread_id="sess-cp02-sys",
        initial_prompt="Прямой системный тест CP-O2",
        initial_prompt_received_at="2026-10-27T10:06:00Z",
        servers=(),
        quotas=OrchestratorQuotas(),
    )
    sys_client = ScriptedAttemptClient(
        [
            ScriptedStep(
                outcome=build_scripted_tool_reply(
                    "answer-user", {"text": "Системная проверка завершена."}, call_id="sys-c1"
                )
            )
        ],
        config=QWEN38_27B_PROFILE.to_model_config(seed=9),
        provenance=ScriptedProvenance(
            leaf_version="0.5",
            fixture_ref="cp02-sys-r1",
            test_id="system/direct/cp-o2-s1",
            variant="A",
        ),
    )
    sys_out, _, _ = await run_system_i06_scenario(
        test_id="system/direct/cp-o2-s1",
        test_hash="f" * 64,
        variant="A",
        repeat=1,
        role="orchestrator",
        state=sys_state,
        instruction="Системная инструкция CP-O2",
        scripted_client=sys_client,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
        journal_store=journal,
        utc_now=scenario_clock,
        bundle_export_dir=sys_bundle_dir,
    )
    sys_tid = str(sys_out.details["trace_id"])
    sys_sha = str(sys_out.details["replay_bundle_inventory_sha256"])

    # ------------------------------------------------------------------
    # 1E. Export strict v2 O-04 bundles via E-F15 BEFORE SQLite deletion
    # ------------------------------------------------------------------
    combined_bundle_dir = tmp_path / "bundle_s1_combined"
    combined_exp = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=combined_bundle_dir,
        scope_keys=None,  # ALL 4 scopes: work + add + eval_node_isolate + eval_system!
        bundle_id="bundle-cp02-s1-combined",
        manifest_extra=_make_manifest_extra(),
        raw_secrets=(CANON_SSH_KEY,),
    )

    work_bundle_dir = tmp_path / "bundle_s1_work"
    work_exp = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=work_bundle_dir,
        scope_keys=[("session", work_sid)],
        bundle_id="bundle-cp02-s1-work",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "work_initial",
                "trace_id": req_work.trace_id,
                "session_id": work_sid,
                "initial_state": work_init_state,
                "local_server_projections": {"web-01": _sample_local_projection()},
                "user_inputs": [work_reply_input],
            }
        ],
        raw_secrets=(CANON_SSH_KEY,),
    )

    add_bundle_dir = tmp_path / "bundle_s1_add"
    add_exp = export_strict_v2_replay_bundle_from_journal(
        journal,
        output_dir=add_bundle_dir,
        scope_keys=[("session", add_sid)],
        bundle_id="bundle-cp02-s1-add",
        manifest_extra=_make_manifest_extra(),
        state_snapshots=[
            {
                "kind": "add_initial",
                "trace_id": req_add.trace_id,
                "session_id": add_sid,
                "initial_state": add_init_state,
                "user_inputs": [add_remark_input, add_confirm_input],
            }
        ],
        receipts=[recheck_dict, recheck_dict, spec_dict, install_receipt_dict, comp_receipt_dict],
        raw_secrets=(CANON_SSH_KEY,),
    )

    # Save external BundleRegistryAnchor to bundle_anchors.json and verify all bundles via Group O!
    anchors_path = tmp_path / "bundle_anchors.json"
    ni_manifest = json.loads((ni_bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    sys_manifest = json.loads((sys_bundle_dir / "manifest.json").read_text(encoding="utf-8"))
    anchor = (
        BundleRegistryAnchor()
        .with_anchor("bundle-cp02-s1-combined", combined_exp.inventory_sha256)
        .with_anchor("bundle-cp02-s1-work", work_exp.inventory_sha256)
        .with_anchor("bundle-cp02-s1-add", add_exp.inventory_sha256)
        .with_anchor(str(ni_manifest["bundle_id"]), ni_res.replay_bundle_inventory_sha256)
        .with_anchor(str(sys_manifest["bundle_id"]), sys_sha)
    )
    anchor.save(anchors_path)
    loaded_anchor = BundleRegistryAnchor.load(anchors_path)

    for bdir in (combined_bundle_dir, work_bundle_dir, add_bundle_dir, ni_bundle_dir, sys_bundle_dir):
        for req_file in STRICT_BUNDLE_REQUIRED_FILES:
            assert (bdir / req_file).is_file(), f"Missing {req_file} in {bdir}"
        assert (bdir / INVENTORY_FILENAME).is_file()
        ver = load_and_verify_replay_bundle(
            bdir,
            registry_anchor=loaded_anchor,
            raw_secrets=(CANON_SSH_KEY,),
        )
        assert ver.ok is True, f"Bundle verification failed for {bdir}: {ver.errors}"
        assert ver.full_replay_verified is True
        for fpath in bdir.iterdir():
            if fpath.is_file():
                assert_no_secrets(fpath.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------
    # 1F. Snapshot U-P12 compute_operator_overview via READ-ONLY SQLite engine
    #     AND cross-check I-13 single-source GPU cost BEFORE deleting SQLite!
    # ------------------------------------------------------------------
    with engine.connect() as flush_conn:
        flush_conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))

    ro_engine = open_readonly_sqlite_engine(stand_db)
    try:
        ov_sqlite_primary = compute_operator_overview(
            ro_engine,
            env="eval",
            include_eval_mixed=False,
            gpu_hourly_rate_usd=0.50,
        )
        ov_sqlite_mixed = compute_operator_overview(
            ro_engine,
            env="eval",
            include_eval_mixed=True,
            gpu_hourly_rate_usd=0.50,
        )
    finally:
        ro_engine.dispose()

    # Primary product SLI includes ONLY work (5 calls) + add (4 calls) = 9 non-fixture calls;
    # eval_node_isolate & eval_system MUST remain excluded from primary SLI!
    assert len(ov_sqlite_primary.requests) == 2
    assert {r.request_id for r in ov_sqlite_primary.requests} == {"req-cp02-work", "req-cp02-add"}
    assert len(ov_sqlite_mixed.requests) == 4
    assert ov_sqlite_primary.slis["format_valid_pct"] == pytest.approx(100.0)
    assert ov_sqlite_primary.attempts_and_ttft["physical_sends"] == 9
    assert ov_sqlite_primary.attempts_and_ttft["ttft"]["measured_attempts"] == 9
    assert ov_sqlite_primary.attempts_and_ttft["ttft"]["denominator_attempts"] == 9
    assert ov_sqlite_primary.gpu_and_cost["measured_attempts"] == 9
    assert ov_sqlite_primary.gpu_and_cost["total_physical_sends"] == 9
    assert ov_sqlite_primary.gpu_and_cost["total_gpu_seconds"] == pytest.approx(9 * 1.8)
    assert ov_sqlite_primary.gpu_and_cost["total_cost_usd"] == pytest.approx(9 * 0.00025)

    # Single-source GPU parity with Group I (I-13) — ZERO double-counting!
    combined_events_raw = json.loads((combined_bundle_dir / "events.json").read_text(encoding="utf-8"))
    primary_events_raw = [
        ev for ev in combined_events_raw if not ev.get("sli_excluded") and not ev.get("is_fixture")
    ]
    i13_gpu_obs = build_gpu_observations_from_model_events(primary_events_raw)
    i13_gpu_summary = summarize_cycle_gpu_costs(i13_gpu_obs, rate_usd_per_hour=0.50)["overall"]
    assert len(i13_gpu_obs) == 9
    assert i13_gpu_summary["known_gpu_seconds"] == pytest.approx(
        ov_sqlite_primary.gpu_and_cost["total_gpu_seconds"]
    )
    assert i13_gpu_summary["total_cost_usd"] == pytest.approx(
        ov_sqlite_primary.gpu_and_cost["total_cost_usd"]
    )
    assert i13_gpu_summary["measured_count"] == ov_sqlite_primary.gpu_and_cost["measured_attempts"]
    assert i13_gpu_summary["total_attempts"] == ov_sqlite_primary.gpu_and_cost["total_physical_sends"]

    # ------------------------------------------------------------------
    # 1G. Physically DELETE SQLite DB + WAL/SHM sidecars (stand wipe!)
    # ------------------------------------------------------------------
    _checkpoint_and_unlink_sqlite(stand_db, engine)

    # ------------------------------------------------------------------
    # 1H. Strict offline replay of ALL 4 traces (work, add, NI, system)
    #     under ReplayIsolationGuard + pytest_socket.disable_socket + httpx_mock
    # ------------------------------------------------------------------
    replay_targets = [
        ("work", work_bundle_dir, req_work.trace_id),
        ("add", add_bundle_dir, req_add.trace_id),
        ("eval_node_isolate", ni_bundle_dir, ni_res.trace_id),
        ("eval_system", sys_bundle_dir, sys_tid),
    ]
    pre_digests = {name: compute_bundle_directory_digest(bdir) for name, bdir, _ in replay_targets}

    pytest_socket.disable_socket(allow_unix_socket=True)
    try:
        for name, bdir, tid in replay_targets:
            with ReplayIsolationGuard() as guard:
                rep = await areplay_trace_strict(
                    bdir,
                    trace_id=tid,
                    registry_anchor=loaded_anchor,
                    isolation_guard=guard,
                    raw_secrets=(CANON_SSH_KEY,),
                )
                iso = guard.build_report()
            assert rep.status == "matched", f"Replay diverged on {name}: {rep.to_dict()}"
            assert rep.full_replay_verified is True
            assert iso.isolated is True, f"Isolation violated on {name}: {iso}"
            assert iso.violations == ()
            assert all(
                cnt.call_count == 0 and cnt.await_count == 0 for cnt in iso.boundary_counts.values()
            ), iso.boundary_counts
            assert iso.httpx_requests_count == 0
            immut = verify_bundle_immutability(pre_digests[name], compute_bundle_directory_digest(bdir))
            assert immut.unchanged is True, f"Bundle mutated during replay of {name}: {immut}"
    finally:
        pytest_socket.enable_socket()

    assert len(httpx_mock.get_requests()) == 0

    # ------------------------------------------------------------------
    # 1I. Post-wipe U-P12 compute_operator_overview_from_bundle ->
    #     EXACT BIT-FOR-BIT PARITY with pre-deletion SQLite overview!
    # ------------------------------------------------------------------
    ov_bundle_primary = compute_operator_overview_from_bundle(
        combined_bundle_dir,
        env="eval",
        include_eval_mixed=False,
        gpu_hourly_rate_usd=0.50,
    )
    ov_bundle_mixed = compute_operator_overview_from_bundle(
        combined_bundle_dir,
        env="eval",
        include_eval_mixed=True,
        gpu_hourly_rate_usd=0.50,
    )
    _assert_overview_bit_for_bit_parity(ov_sqlite_primary, ov_bundle_primary)
    _assert_overview_bit_for_bit_parity(ov_sqlite_mixed, ov_bundle_mixed)


# ---------------------------------------------------------------------------
# Scenario 2: Joint Corruption Parity — Missing & Conflicting MDV +
# Interrupted O-03-T11 delegate (SQLite vs O-04 Bundle vs E-F14 score_format_events)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cp_o2_scenario_2_joint_corruption_parity_missing_and_conflicting_mdv_plus_model_limit_delegate(
    tmp_path: Path,
) -> None:
    """CP-O2 Scenario 2: 3-way parity (SQLite vs E-F15 O-04 bundle vs E-F14 score_format_events) on clean, missing MDV, conflicting MDV, and O-03-T11 model_limit delegate."""
    # --- Part A: Pure 2-reply non-fixture slice (exact 1/2 evaluated -> valid_pct=None, NO fake 1/1!) ---
    db_a = tmp_path / "s2_two_replies.sqlite"
    eng_a = create_sqlite_engine(f"sqlite:///{db_a}")
    create_schema(eng_a)
    j_a = JournalStore(eng_a, env="eval", series_id="cp-o2-s2a")
    j_a.open_session("sess-s2a", mode="work")
    req_a = j_a.start_request(
        scope_kind="session", scope_id="sess-s2a", request_kind="work_prompt", request_id="req-s2a"
    )
    for idx, (mc_id, call_id) in enumerate((("mc-s2a-1", "c-s2a-1"), ("mc-s2a-2", "c-s2a-2")), start=1):
        j_a.record_model_started(
            "sess-s2a",
            role="local",
            turn_id=f"t-s2a-{idx}",
            model_call_id=mc_id,
            attempt_no=1,
            model_input={},
            sent_http_json={},
            parent_context=req_a.telemetry_parent,
        )
        j_a.record_model_finished(
            "sess-s2a",
            role="local",
            turn_id=f"t-s2a-{idx}",
            model_call_id=mc_id,
            attempt_no=1,
            status="ok",
            elapsed_ns=500_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            parent_context=req_a.telemetry_parent,
        )
        j_a.record_tool_finished(
            "sess-s2a",
            call_id=call_id,
            name="host.now_resources",
            args={},
            outcome="ok",
            result={"data": [], "observed_at": "2026-10-27T10:00:00Z", "warnings": [], "truncated": False},
            role="local",
            turn_id=f"t-s2a-{idx}",
            model_call_id=mc_id,
            parent_context=req_a.telemetry_parent,
        )
    j_a.finish_request(req_a.request_id, outcome="completed")

    bundle_a = tmp_path / "bundle_s2a_clean"
    export_strict_v2_replay_bundle_from_journal(
        j_a,
        output_dir=bundle_a,
        scope_keys=[("session", "sess-s2a")],
        bundle_id="bundle-cp02-s2a",
        manifest_extra=_make_manifest_extra(),
    )
    with eng_a.connect() as c:
        c.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    eng_a.dispose()

    # Copy SQLite + Bundle for Missing MDV check (delete mc-s2a-1 MDV while tool.finished remains!)
    db_a_miss = tmp_path / "s2_two_replies_miss.sqlite"
    shutil.copyfile(db_a, db_a_miss)
    eng_a_miss = create_sqlite_engine(f"sqlite:///{db_a_miss}")
    with eng_a_miss.begin() as c:
        c.execute(text("DELETE FROM model_dispatch_validations WHERE model_call_id = 'mc-s2a-1'"))

    bundle_a_miss = tmp_path / "bundle_s2a_miss"
    shutil.copytree(bundle_a, bundle_a_miss)
    mdv_a = json.loads((bundle_a_miss / "model_dispatch_validations.json").read_text(encoding="utf-8"))
    mdv_a_miss = [m for m in mdv_a if m["model_call_id"] != "mc-s2a-1"]
    (bundle_a_miss / "model_dispatch_validations.json").write_text(json.dumps(mdv_a_miss), encoding="utf-8")
    _recompute_bundle_inventory(bundle_a_miss)

    evs_a = json.loads((bundle_a_miss / "events.json").read_text(encoding="utf-8"))
    ov_a_sql_miss = compute_operator_overview(eng_a_miss, env="eval")
    ov_a_bun_miss = compute_operator_overview_from_bundle(bundle_a_miss, env="eval")
    ef14_a_miss = score_format_events(evs_a, model_dispatch_validations=mdv_a_miss, schema_version=2)
    eng_a_miss.dispose()

    # ALL THREE MUST report 1/2 evaluated, valid_pct=None (ZERO tool.finished fallback -> NO fake 1/1!)
    assert ov_a_sql_miss.format_breakdown == ov_a_bun_miss.format_breakdown
    for ov in (ov_a_sql_miss, ov_a_bun_miss):
        assert ov.format_breakdown["format_valid_count"] == 1
        assert ov.format_breakdown["denominator"] == 2
        assert ov.slis["format_valid_pct"] is None
        assert ov.format_breakdown["format_valid_pct"] is None
        assert ov.format_breakdown["fmt_json_fail_pct"] is None
        assert ov.format_breakdown["fmt_schema_fail_pct"] is None
        assert ov.format_breakdown["incomplete"] is True
        assert any(g.code == "missing_dispatch_validation" and g.model_call_id == "mc-s2a-1" for g in ov.gaps)
    assert ef14_a_miss.candidate_evaluated == 1
    assert ef14_a_miss.candidate_denominator == 2
    assert ef14_a_miss.format_valid_value is None
    assert ef14_a_miss.fmt_json_value is None
    assert ef14_a_miss.fmt_schema_value is None
    assert any(g.get("model_call_id") == "mc-s2a-1" for g in ef14_a_miss.gaps)

    # --- Part B: Combined real DB with 2 valid non-fixture replies with tool.finished PLUS
    #     real work_graph O-03-T11 interrupted delegate hitting model_limit (ZERO tool.finished on delegate!) ---
    db_b = tmp_path / "s2_combined_o03t11.sqlite"
    eng_b = create_sqlite_engine(f"sqlite:///{db_b}")
    create_schema(eng_b)
    clk_b = StepScenarioClock(start=datetime(2026, 10, 27, 11, 0, 0, tzinfo=UTC), step_s=2)
    j_b = JournalStore(eng_b, env="eval", series_id="cp-o2-s2b")

    # Session 1: 2 valid non-fixture model replies with tool.finished
    j_b.open_session("sess-s2b-ok", mode="work", ts=clk_b(), clock_source="scenario_clock", env="eval")
    req_ok = j_b.start_request(
        scope_kind="session",
        scope_id="sess-s2b-ok",
        request_kind="work_prompt",
        request_id="req-s2b-ok",
        ts=clk_b(),
        clock_source="scenario_clock",
        env="eval",
    )
    for idx, (mc_id, cid) in enumerate((("mc-ok-1", "c-ok-1"), ("mc-ok-2", "c-ok-2")), start=1):
        j_b.record_model_started(
            "sess-s2b-ok",
            role="local",
            turn_id=f"tok-{idx}",
            model_call_id=mc_id,
            attempt_no=1,
            model_input={},
            sent_http_json={},
            ts=clk_b(),
            clock_source="scenario_clock",
            parent_context=req_ok.telemetry_parent,
        )
        j_b.record_model_finished(
            "sess-s2b-ok",
            role="local",
            turn_id=f"tok-{idx}",
            model_call_id=mc_id,
            attempt_no=1,
            status="ok",
            elapsed_ns=400_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            ts=clk_b(),
            clock_source="scenario_clock",
            parent_context=req_ok.telemetry_parent,
        )
        j_b.record_tool_finished(
            "sess-s2b-ok",
            call_id=cid,
            name="host.now_resources",
            args={},
            outcome="ok",
            result={
                "data": [{"cpu_pct": 20.0}],
                "observed_at": "2026-10-27T11:00:05Z",
                "warnings": [],
                "truncated": False,
            },
            role="local",
            turn_id=f"tok-{idx}",
            model_call_id=mc_id,
            ts=clk_b(),
            clock_source="scenario_clock",
            parent_context=req_ok.telemetry_parent,
        )
    j_b.finish_request(req_ok.request_id, outcome="completed", ts=clk_b(), clock_source="scenario_clock")

    # Session 2: Real work_graph O-03-T11 interrupted delegate hitting model_limit at 98 -> 100 (is_fixture=False!)
    lim_sid = "sess-s2b-limit"
    j_b.open_session(lim_sid, mode="work", ts=clk_b(), clock_source="scenario_clock", env="eval")
    lim_budget = SessionCallBudget.for_mode("work", used=98)
    lim_envelopes = [
        _ollama_tool_envelope(
            "delegate", {"server-name": "web-01", "prompt": "Проверь хост на границе лимита"}
        ),
        _ollama_tool_envelope("answer", {"text": "Ответ локального агента на 100-м вызове."}),
    ]
    async with OllamaAttempt(
        TEST_MODEL_CONFIG,
        transport=_make_ollama_queue_transport(lim_envelopes, ttft_ns=40_000_000),
    ) as lim_ollama:
        lim_tr = TurnRunner(
            lim_ollama,
            ContextBudgetGate(QWEN38_27B_PROFILE),
            admission=lim_budget,
            utc_now=clk_b,
        )
        lim_reader = StrictReplayHostReader(before_delegate_outcomes=(None,))
        lim_deps = WorkGraphDeps(
            turn_runner=lim_tr,
            instruction=load_orchestrator_prompt(),
            local_agent_instruction=load_local_agent_prompt(),
            journal=j_b,
            host_reader_factory=lambda _t, _c: lim_reader,
            local_agent_projection_loader=lambda _t: _sample_local_projection(),
            transport_credentials=ReplaySentinelCredentials(),
            admission_factory=lambda _s, _m, _i: lim_budget,
            env="eval",
            is_fixture=False,
            clock_fn=clk_b,
            run_id_factory=make_replay_sequence_factory(["run-s2b-lim"], label="s2b_rl"),
            turn_id_factory=make_replay_sequence_factory(["tlim-1", "tlim-2"], label="s2b_tl"),
            model_call_id_factory=make_replay_sequence_factory(["mclim-del", "mclim-ans"], label="s2b_mcl"),
        )
        req_lim = j_b.start_request(
            scope_kind="session",
            scope_id=lim_sid,
            request_kind="work_prompt",
            request_id="req-s2b-limit",
            ts=clk_b(),
            clock_source="scenario_clock",
            env="eval",
        )
        out_lim = await compile_work_graph(lim_deps, checkpointer=InMemorySaver()).ainvoke(
            {
                "session_id": lim_sid,
                "servers": _sample_servers_wire(),
                "initial_prompt": "Проверь web-01 при лимите",
                "initial_prompt_received_at": clk_b().isoformat(),
                "initial_model_calls": 98,
            },
            config={"configurable": {"thread_id": lim_sid}},
        )
        assert out_lim.get("close_reason") == "model_limit"
        j_b.close_session(lim_sid, reason="model_limit", ts=clk_b(), clock_source="scenario_clock")
        j_b.finish_request(
            req_lim.request_id,
            outcome="closed",
            close_reason="model_limit",
            ts=clk_b(),
            clock_source="scenario_clock",
        )

    bundle_b_clean = tmp_path / "bundle_s2b_clean"
    export_strict_v2_replay_bundle_from_journal(
        j_b,
        output_dir=bundle_b_clean,
        scope_keys=None,
        bundle_id="bundle-cp02-s2b",
        manifest_extra=_make_manifest_extra(),
    )
    with eng_b.connect() as c:
        c.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
    eng_b.dispose()

    evs_b = json.loads((bundle_b_clean / "events.json").read_text(encoding="utf-8"))
    mdv_b = json.loads((bundle_b_clean / "model_dispatch_validations.json").read_text(encoding="utf-8"))
    # Confirm O-03-T11 invariant: ZERO synthetic tool.finished for delegate, yet valid MDV exists for mclim-del!
    assert not any(
        e.get("kind") == "tool.finished" and (e.get("payload") or {}).get("name") == "delegate" for e in evs_b
    )
    assert any(m["model_call_id"] == "mclim-del" and m["format_valid"] in (1, True) for m in mdv_b)

    # 1. CLEAN check: SQLite == Bundle == E-F14 score_format_events (all 4 calls evaluated = 100%, including mclim-del!)
    ro_b_clean = open_readonly_sqlite_engine(db_b)
    try:
        ov_b_sql_clean = compute_operator_overview(ro_b_clean, env="eval")
    finally:
        ro_b_clean.dispose()
    ov_b_bun_clean = compute_operator_overview_from_bundle(bundle_b_clean, env="eval")
    ef14_b_clean = score_format_events(evs_b, model_dispatch_validations=mdv_b, schema_version=2)

    _assert_overview_bit_for_bit_parity(ov_b_sql_clean, ov_b_bun_clean)
    assert ov_b_sql_clean.format_breakdown["denominator"] == 4
    assert ov_b_sql_clean.format_breakdown["format_valid_count"] == 4
    assert ov_b_sql_clean.slis["format_valid_pct"] == pytest.approx(100.0)
    assert ef14_b_clean.candidate_denominator == 4
    assert ef14_b_clean.candidate_evaluated == 4
    assert ef14_b_clean.format_valid_value == pytest.approx(1.0)
    assert ef14_b_clean.fmt_json_value == pytest.approx(1.0)
    assert ef14_b_clean.fmt_schema_value == pytest.approx(1.0)

    # 2. MISSING MDV check: delete mc-ok-1 (whose tool.finished IS still present!) in SQLite copy & bundle copy
    db_b_miss = tmp_path / "s2b_miss.sqlite"
    shutil.copyfile(db_b, db_b_miss)
    eng_b_miss = create_sqlite_engine(f"sqlite:///{db_b_miss}")
    with eng_b_miss.begin() as c:
        c.execute(text("DELETE FROM model_dispatch_validations WHERE model_call_id = 'mc-ok-1'"))

    bundle_b_miss = tmp_path / "bundle_s2b_miss"
    shutil.copytree(bundle_b_clean, bundle_b_miss)
    mdv_b_miss = [m for m in mdv_b if m["model_call_id"] != "mc-ok-1"]
    (bundle_b_miss / "model_dispatch_validations.json").write_text(json.dumps(mdv_b_miss), encoding="utf-8")
    _recompute_bundle_inventory(bundle_b_miss)

    ov_b_sql_miss = compute_operator_overview(eng_b_miss, env="eval")
    ov_b_bun_miss = compute_operator_overview_from_bundle(bundle_b_miss, env="eval")
    ef14_b_miss = score_format_events(evs_b, model_dispatch_validations=mdv_b_miss, schema_version=2)
    eng_b_miss.dispose()

    assert ov_b_sql_miss.format_breakdown == ov_b_bun_miss.format_breakdown
    for ov in (ov_b_sql_miss, ov_b_bun_miss):
        assert ov.format_breakdown["format_valid_count"] == 3
        assert ov.format_breakdown["denominator"] == 4
        assert ov.slis["format_valid_pct"] is None
        assert ov.format_breakdown["fmt_json_fail_pct"] is None
        assert ov.format_breakdown["fmt_schema_fail_pct"] is None
        assert ov.format_breakdown["incomplete"] is True
        assert any(g.code == "missing_dispatch_validation" and g.model_call_id == "mc-ok-1" for g in ov.gaps)
    assert ef14_b_miss.candidate_evaluated == 3
    assert ef14_b_miss.candidate_denominator == 4
    assert ef14_b_miss.format_valid_value is None
    assert ef14_b_miss.fmt_json_value is None
    assert ef14_b_miss.fmt_schema_value is None
    assert any(
        g.get("scope_kind") == "session"
        and g.get("scope_id") == "sess-s2b-ok"
        and g.get("model_call_id") == "mc-ok-1"
        for g in ef14_b_miss.gaps
    )

    # 3. CONFLICTING MDV check: mutate fmt_schema=0 on mc-ok-1 (conflicting with model.finished fmt_schema=True & format_valid=1!)
    db_b_conf = tmp_path / "s2b_conf.sqlite"
    shutil.copyfile(db_b, db_b_conf)
    eng_b_conf = create_sqlite_engine(f"sqlite:///{db_b_conf}")
    with eng_b_conf.begin() as c:
        c.execute(
            text("UPDATE model_dispatch_validations SET fmt_schema = 0 WHERE model_call_id = 'mc-ok-1'")
        )

    bundle_b_conf = tmp_path / "bundle_s2b_conf"
    shutil.copytree(bundle_b_clean, bundle_b_conf)
    mdv_b_conf = [({**m, "fmt_schema": 0} if m["model_call_id"] == "mc-ok-1" else m) for m in mdv_b]
    (bundle_b_conf / "model_dispatch_validations.json").write_text(json.dumps(mdv_b_conf), encoding="utf-8")
    _recompute_bundle_inventory(bundle_b_conf)

    ov_b_sql_conf = compute_operator_overview(eng_b_conf, env="eval")
    ov_b_bun_conf = compute_operator_overview_from_bundle(bundle_b_conf, env="eval")
    ef14_b_conf = score_format_events(evs_b, model_dispatch_validations=mdv_b_conf, schema_version=2)
    eng_b_conf.dispose()

    assert ov_b_sql_conf.format_breakdown == ov_b_bun_conf.format_breakdown
    for ov in (ov_b_sql_conf, ov_b_bun_conf):
        assert ov.has_conflicts is True
        assert ov.slis["format_valid_pct"] is None
        assert ov.format_breakdown["fmt_schema_fail_pct"] is None
        assert ov.format_breakdown["incomplete"] is True
        assert any(
            g.code == "conflicting_dispatch_validation" and g.model_call_id == "mc-ok-1" for g in ov.gaps
        )
    assert ef14_b_conf.format_valid_value is None
    assert ef14_b_conf.fmt_schema_value is None
    assert len(ef14_b_conf.conflicts) >= 1
    assert any("sess-s2b-ok" in str(c) and "mc-ok-1" in str(c) for c in ef14_b_conf.conflicts)


# ---------------------------------------------------------------------------
# Scenario 3: Read-Only /api/operator/* + /operator SPA Integration Parity
# (Phoenix 01c proxy/header firewall, client zero-network, OpenAPI isolation)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cp_o2_scenario_3_readonly_operator_api_and_spa_integration_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CP-O2 Scenario 3: Real create_app /api/operator/* + /operator parity, 01c Phoenix isolation, client 0 sockets, OpenAPI firewall."""
    db_path = tmp_path / "cp_o2_s3.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    try:
        create_schema(engine)
        exporter = InMemorySpanExporter()
        telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=exporter)
        store = JournalStore(engine, env="eval", series_id="cp-o2-s3", telemetry=telemetry)

        store.open_session("sess-s3-work", mode="work")
        req = store.start_request(
            scope_kind="session",
            scope_id="sess-s3-work",
            request_kind="work_prompt",
            request_id="req-s3-1",
        )
        store.record_message(
            "sess-s3-work",
            speaker="user",
            text="CANARY_USER_CHAT 203.0.113.42 root@prod-host",
            parent_context=req.telemetry_parent,
        )
        ms_pos = store.record_model_started(
            "sess-s3-work",
            role="local",
            turn_id="ts3-1",
            model_call_id="mcs3-1",
            attempt_no=1,
            model_input={"prompt": "CANARY_SECRET_PROMPT"},
            sent_http_json={"messages": [{"content": "CANARY_WIRE_BODY"}]},
            parent_context=req.telemetry_parent,
        )
        mf_pos = store.record_model_finished(
            "sess-s3-work",
            role="local",
            turn_id="ts3-1",
            model_call_id="mcs3-1",
            attempt_no=1,
            status="ok",
            elapsed_ns=900_000_000,
            expected_tool=True,
            format_valid=True,
            fmt_json=True,
            fmt_schema=True,
            executed=True,
            thinking="CANARY_THINKING_TEXT",
            output={"content": "CANARY_MODEL_OUTPUT"},
            extra_metrics={"active_gpu_time_ns": 1_800_000_000, "gpu_complete": True, "ttft_ns": 60_000_000},
            parent_context=req.telemetry_parent,
        )
        store.record_tool_started(
            "sess-s3-work",
            call_id="cs3-1",
            name="host.volumes_usage",
            args={"host": "203.0.113.42", "note": "CANARY_TOOL_ARG"},
            role="local",
            turn_id="ts3-1",
            model_call_id="mcs3-1",
            tool_class="handle_a",
            parent_context=req.telemetry_parent,
        )
        tf_pos = store.record_tool_finished(
            "sess-s3-work",
            call_id="cs3-1",
            name="host.volumes_usage",
            args={"host": "203.0.113.42", "note": "CANARY_TOOL_ARG"},
            outcome="ok",
            result={
                "data": [{"mount": "/var", "detail": "CANARY_TOOL_RESULT"}],
                "observed_at": "2026-10-20T12:00:00Z",
                "warnings": [],
                "truncated": False,
            },
            role="local",
            turn_id="ts3-1",
            model_call_id="mcs3-1",
            tool_class="handle_a",
            parent_context=req.telemetry_parent,
        )
        store.finish_request(req.request_id, outcome="completed")

        # Defense-in-depth U-P15 probe: directly inject raw SSH PEM private key + auth secret fields
        # into SQLite payload (bypassing JournalStore write guard) to prove /traces/{id} scrubs them!
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE journal_events SET payload = :p WHERE event_id = :eid"),
                {
                    "p": json.dumps(
                        {
                            "name": "host.volumes_usage",
                            "args": {
                                "host": "203.0.113.42",
                                "note": "CANARY_TOOL_ARG",
                                "ssh_key": "CANARY_RAW_SSH_KEY_FIELD",
                                "phoenix_api_key": "CANARY_PHOENIX_TOKEN",
                            },
                            "outcome": "ok",
                            "executed": True,
                            "is_fixture": False,
                            "fixture_ref": None,
                            "tool_class": "handle_a",
                            "result": {
                                "data": [
                                    {
                                        "mount": "/var",
                                        "detail": "CANARY_TOOL_RESULT",
                                        "pem_leak": CANON_SSH_KEY,
                                    }
                                ],
                                "observed_at": "2026-10-20T12:00:00Z",
                                "warnings": [],
                                "truncated": False,
                            },
                        },
                        ensure_ascii=False,
                    ),
                    "eid": tf_pos.event_id,
                },
            )

        direct_ov = compute_operator_overview(engine, env="eval", gpu_hourly_rate_usd=0.50)

        # 01c ambient env poisoning: proxy & ambient header env vars MUST be ignored (trust_env=False!)
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
        monkeypatch.setenv("PHOENIX_CLIENT_HEADERS", "x-ambient-canary=LEAKED_AMBIENT_HEADER")
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-otel-canary=LEAKED_OTEL_HEADER")

        span_node_id_by_span_id: dict[str, str] = {}
        phoenix_span_records: list[dict[str, Any]] = []
        for idx, sp in enumerate(exporter.get_finished_spans()):
            sp_ctx = sp.get_span_context()
            if sp_ctx is None or f"{sp_ctx.trace_id:032x}" != req.trace_id:
                continue
            sid_hex = f"{sp_ctx.span_id:016x}"
            # Distinct Phoenix 22.3.0 Relay Global IDs with `==` padding (e.g. "U3BhbjoxMjg5MA==").
            node_id = base64.b64encode(f"Span:{12890 + idx}".encode("ascii")).decode("ascii")
            span_node_id_by_span_id[sid_hex.lower()] = node_id
            phoenix_span_records.append(
                {
                    "id": node_id,
                    "context": {
                        "trace_id": f"{sp_ctx.trace_id:032x}",
                        "span_id": sid_hex,
                    },
                    "parent_id": f"{sp.parent.span_id:016x}" if sp.parent is not None else None,
                }
            )
        assert req.root_span_id is not None
        assert req.root_span_id.lower() in span_node_id_by_span_id
        assert len(span_node_id_by_span_id) >= 2

        captured_phoenix_headers: list[dict[str, str]] = []
        phoenix_down = False

        def _phoenix_handler(request: httpx.Request) -> httpx.Response:
            captured_phoenix_headers.append({k.lower(): v for k, v in request.headers.items()})
            if phoenix_down:
                raise httpx.ConnectError("Phoenix unreachable")
            if request.url.path == "/healthz":
                return httpx.Response(200, json={"ok": True})
            if request.url.path == "/arize_phoenix_version":
                return httpx.Response(200, text="22.3.0")
            if request.url.path == "/v1/projects":
                return httpx.Response(
                    200,
                    json={"data": [{"id": "UHJvamVjdDox", "name": "default"}], "next_cursor": None},
                )
            if request.url.path.endswith("/spans"):
                return httpx.Response(
                    200,
                    json={
                        "data": phoenix_span_records,
                        "next_cursor": None,
                    },
                )
            return httpx.Response(404)

        static_dir = tmp_path / "spa_dist"
        static_dir.mkdir()
        (static_dir / "index.html").write_text(
            "<!doctype html><html><body>CP_O2_SPA_SHELL</body></html>", encoding="utf-8"
        )

        eval_cfg = build_stand_config(
            db_url=f"sqlite:///{db_path}",
            tracing_enabled=True,
            phoenix_otlp_endpoint="http://phoenix.local:6006/v1/traces",
            phoenix_api_key="CANARY_PHOENIX_TOKEN",
            static_dir=static_dir,
        )
        eval_app = create_app(
            engine=engine,
            journal=store,
            config=eval_cfg,
            telemetry=telemetry,
            phoenix_base_url="http://phoenix.local:6006",
            phoenix_transport=httpx.MockTransport(_phoenix_handler),
        )

        # OpenAPI schema isolation: /api/operator/* MUST have include_in_schema=False AND be absent from frontend/openapi.json!
        app_openapi_paths = set((eval_app.openapi().get("paths") or {}).keys())
        assert not any(p.startswith("/api/operator") for p in app_openapi_paths), app_openapi_paths
        committed_openapi = json.loads(OPENAPI_SPEC_PATH.read_text(encoding="utf-8"))
        committed_paths = set((committed_openapi.get("paths") or {}).keys())
        assert not any(p.startswith("/api/operator") for p in committed_paths), committed_paths

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=eval_app),
            base_url="http://testserver",
        ) as client:
            spa_resp = await client.get("/operator")
            assert spa_resp.status_code == 200
            assert "CP_O2_SPA_SHELL" in spa_resp.text
            assert spa_resp.headers["cache-control"] == "no-store"

            ov_resp = await client.get("/api/operator/overview")
            assert ov_resp.status_code == 200
            assert ov_resp.headers["cache-control"] == "no-store"
            ov_json = ov_resp.json()
            assert ov_json["phoenix_status"] == "available"
            assert ov_json["slis"] == direct_ov.slis
            assert ov_json["format_breakdown"] == direct_ov.format_breakdown
            assert ov_json["attempts_and_ttft"] == direct_ov.attempts_and_ttft
            assert ov_json["gpu_and_cost"] == direct_ov.gpu_and_cost
            assert ov_json["sessions_summary"] == direct_ov.sessions_summary

            reqs_resp = await client.get("/api/operator/requests")
            assert reqs_resp.status_code == 200
            assert reqs_resp.headers["cache-control"] == "no-store"
            reqs_json = reqs_resp.json()
            assert reqs_json["total_count"] == 1
            assert reqs_json["items"][0]["request_id"] == "req-s3-1"
            assert reqs_json["items"][0]["trace_id"] == req.trace_id

            tr_resp = await client.get(f"/api/operator/traces/{req.trace_id}")
            assert tr_resp.status_code == 200
            assert tr_resp.headers["cache-control"] == "no-store"
            tr_json = tr_resp.json()
            assert tr_json["phoenix_status"] == "verified"
            expected_phoenix_trace_url = (
                f"http://phoenix.local:6006/projects/UHJvamVjdDox/traces/{req.trace_id}"
            )
            assert tr_json["phoenix_url"] == expected_phoenix_trace_url
            assert "/projects/default/" not in tr_resp.text
            assert "selectedSpanId=" not in tr_resp.text

            # Phoenix 22.3.0 Relay span deep links (`?selectedSpanNodeId=` with `==` -> `%3D%3D`)!
            steps_with_span = [s for s in tr_json["steps"] if s["span_id"] is not None]
            assert len(steps_with_span) >= 3
            for step in steps_with_span:
                expected_node_id = span_node_id_by_span_id[step["span_id"].lower()]
                assert expected_node_id.endswith("==")
                expected_span_url = (
                    f"{expected_phoenix_trace_url}?selectedSpanNodeId={quote(expected_node_id, safe='')}"
                )
                assert "%3D%3D" in expected_span_url
                assert step["phoenix_span_verified"] is True
                assert step["phoenix_span_url"] == expected_span_url
            for step in tr_json["steps"]:
                if step["span_id"] is None:
                    assert step["phoenix_span_url"] is None

            # Strict minimization on /overview & /requests: ZERO prompts, chat, thinking, raw tool args/results,
            # IPs, SSH PEM blocks, private key fields, or Phoenix tokens!
            for body in (ov_resp.text, reqs_resp.text):
                for forbidden in (
                    "CANARY_USER_CHAT",
                    "CANARY_SECRET_PROMPT",
                    "CANARY_WIRE_BODY",
                    "CANARY_THINKING_TEXT",
                    "CANARY_MODEL_OUTPUT",
                    "CANARY_TOOL_ARG",
                    "CANARY_TOOL_RESULT",
                    "CANARY_RAW_SSH_KEY_FIELD",
                    "CANARY_PHOENIX_TOKEN",
                    "203.0.113.42",
                    "BEGIN OPENSSH PRIVATE KEY",
                    "b3BlbnNzaC1rZXktdjEAAAAACmNwbzEtdGVzdC1rZXktbm90LXJlYWw=",
                ):
                    assert forbidden not in body

            # U-P15 Direct User Override on /api/operator/traces/{trace_id}:
            # Raw SSH PEM private key blocks + explicit private-key / phoenix_api_key auth secrets MUST stay
            # 100% scrubbed, while unredacted operator diagnostic fields are cleanly available!
            for forbidden_secret in (
                "BEGIN OPENSSH PRIVATE KEY",
                "END OPENSSH PRIVATE KEY",
                "b3BlbnNzaC1rZXktdjEAAAAACmNwbzEtdGVzdC1rZXktbm90LXJlYWw=",
                "CANARY_RAW_SSH_KEY_FIELD",
                "CANARY_PHOENIX_TOKEN",
            ):
                assert forbidden_secret not in tr_resp.text

            tr_steps_by_id = {s["event_id"]: s for s in tr_json["steps"]}
            assert tr_json["task_digest"]["user_prompts"] == ["CANARY_USER_CHAT 203.0.113.42 root@prod-host"]
            assert tr_json["task_digest"]["agents_invoked"] == ["local"]
            assert tr_json["task_digest"]["tools_invoked_count"] == 1
            assert tr_json["task_digest"]["model_calls_count"] == 1
            assert tr_json["task_digest"]["total_gpu_seconds"] == pytest.approx(1.8)
            assert tr_json["task_digest"]["total_gpu_cost_usd"] == pytest.approx(1.8 * 0.50 / 3600.0)
            assert tr_steps_by_id[ms_pos.event_id]["model_input_messages"] == [
                {"content": "CANARY_WIRE_BODY"}
            ]
            assert tr_steps_by_id[mf_pos.event_id]["thinking"] == "CANARY_THINKING_TEXT"
            assert tr_steps_by_id[mf_pos.event_id]["model_output"] == {"content": "CANARY_MODEL_OUTPUT"}
            assert tr_steps_by_id[tf_pos.event_id]["tool_args"] == {
                "host": "203.0.113.42",
                "note": "CANARY_TOOL_ARG",
                "ssh_key": "[REDACTED_PRIVATE_KEY]",
                "phoenix_api_key": "[REDACTED_PRIVATE_KEY]",
            }
            assert tr_steps_by_id[tf_pos.event_id]["tool_result"]["data"] == [
                {
                    "mount": "/var",
                    "detail": "CANARY_TOOL_RESULT",
                    "pem_leak": "[REDACTED_PRIVATE_KEY]",
                }
            ]

            # Verify 01c explicit Bearer token & zero ambient env header leakage!
            assert captured_phoenix_headers
            for hdrs in captured_phoenix_headers:
                assert hdrs.get("authorization") == "Bearer CANARY_PHOENIX_TOKEN"
                assert "x-ambient-canary" not in hdrs
                assert "x-otel-canary" not in hdrs

            # Phoenix down -> 200 with intact SQLite metrics + explicit phoenix_unreachable gap!
            phoenix_down = True
            ov_down = await client.get("/api/operator/overview")
            assert ov_down.status_code == 200
            assert ov_down.json()["phoenix_status"] == "unreachable"
            assert ov_down.json()["gpu_and_cost"] == direct_ov.gpu_and_cost
            assert any(g["code"] == "phoenix_unreachable" for g in ov_down.json()["gaps"])

        await eval_app.state.services.session_manager.shutdown()
        telemetry.shutdown()
    finally:
        engine.dispose()

    # Client mode: ZERO outbound Phoenix / network sockets enforced via pytest-socket!
    client_db = tmp_path / "cp_o2_s3_client.sqlite"
    c_eng = create_sqlite_engine(f"sqlite:///{client_db}")
    try:
        create_schema(c_eng)
        c_store = JournalStore(c_eng, env="client")
        c_store.open_session("sess-s3-cli", mode="work")
        c_req = c_store.start_request(
            scope_kind="session", scope_id="sess-s3-cli", request_kind="work_prompt"
        )
        c_store.finish_request(c_req.request_id, outcome="completed")
        c_app = create_app(
            engine=c_eng,
            journal=c_store,
            config=build_client_config(db_url=f"sqlite:///{client_db}"),
        )
        pytest_socket.disable_socket()
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=c_app),
                base_url="http://testserver",
            ) as c_client:
                c_ov = await c_client.get("/api/operator/overview")
                assert c_ov.status_code == 200
                assert c_ov.json()["phoenix_status"] == "disabled_client"

                c_reqs = await c_client.get("/api/operator/requests")
                assert c_reqs.status_code == 200
                assert c_reqs.json()["total_count"] == 1

                c_tr = await c_client.get(f"/api/operator/traces/{c_req.trace_id}")
                assert c_tr.status_code == 200
                assert c_tr.json()["phoenix_status"] == "disabled_client"
                assert c_tr.json()["phoenix_url"] is None
        finally:
            pytest_socket.enable_socket()
        await c_app.state.services.session_manager.shutdown()
    finally:
        c_eng.dispose()


# ---------------------------------------------------------------------------
# Scenario 4a (Peer Bug #1 Guard): Real E-F14 build_reproducible_manifest(...,
# build_profile=get_build_profile("qwen38-27b")) -> I-13 strict validator
# ---------------------------------------------------------------------------


def test_cp_o2_scenario_4a_i13_manifest_parity_with_ef14_build_profile() -> None:
    """CP-O2 Scenario 4a: Real E-F14 build_reproducible_manifest(qwen38-27b) MUST pass I-13 validate_strict_manifest_schedule_and_params."""
    profile_27b = get_build_profile("qwen38-27b")
    repeats_map = {
        "e2e/work/flip_3x": 3,
        "e2e/work/recover_2x": 2,
        "e2e/work/chain_1x": 1,
    }
    promoted = ("e2e/work/flip_3x",)
    sched_spec = _make_strict_321_schedule(repeats_map, promoted)
    selected_leaves = [
        {
            "test_id": tid,
            "variant": "default",
            "test_hash": hashlib.sha256(tid.encode()).hexdigest(),
            "mode": "e2e",
        }
        for tid in repeats_map
    ]
    manifest = build_reproducible_manifest(
        run_id="cp-o2-s4a-27b",
        portion="minimum",
        modes=["e2e"],
        selected_leaves=selected_leaves,
        dataset_hash="d" * 64,
        role_prompt_hashes={"orchestrator": "1" * 64, "local": "2" * 64},
        build_profile=profile_27b,
        gpu_hourly_rate_usd=0.50,
        repeat_schedule_spec=sched_spec,
    )
    # STRICT I-13 validation — zero workarounds!
    validated = validate_strict_manifest_schedule_and_params(
        manifest,
        expected_model_tag=profile_27b.model_tag,
        expected_candidate_id="qwen38-27b",
        expected_repeat_schedule="3-2-1",
        expected_repeat_schedule_hash=sched_spec.repeat_schedule_hash,
        expected_promoted_to_3x=promoted,
        expected_repeats_by_test_id=repeats_map,
        require_positive_temperature=True,
    )
    assert validated.repeat_schedule == "3-2-1"
    assert validated.repeat_schedule_hash == sched_spec.repeat_schedule_hash
    assert validated.planned_units_total == 6


# ---------------------------------------------------------------------------
# Scenario 4b (Peer Bug #2 Guard): 3-Way GPU Honesty Parity Across
# I-13 summarize_cycle_gpu_costs == E-F14 recompute_reproducible_summary ==
# U-P12 compute_operator_overview_from_bundle
# ---------------------------------------------------------------------------


def test_cp_o2_scenario_4b_three_way_gpu_honesty_i13_ef14_up12(tmp_path: Path) -> None:
    """CP-O2 Scenario 4b: Real active_gpu_time_ns + incomplete gpu_complete=False MUST match 100% across I-13, E-F14, and U-P12."""
    db_path = tmp_path / "s4b_gpu.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    store = JournalStore(engine, env="eval", series_id="cp-o2-s4b")
    store.open_session("sess-s4b", mode="work")
    req = store.start_request(
        scope_kind="session", scope_id="sess-s4b", request_kind="work_prompt", request_id="req-s4b"
    )

    # Attempt 1: Complete real TurnRunner payload (active_gpu_time_ns = 1.8s -> $0.00025 at $0.50/h)
    store.record_model_started(
        "sess-s4b",
        role="local",
        turn_id="t-g1",
        model_call_id="mc-g1",
        attempt_no=1,
        model_input={},
        sent_http_json={},
        parent_context=req.telemetry_parent,
    )
    store.record_model_finished(
        "sess-s4b",
        role="local",
        turn_id="t-g1",
        model_call_id="mc-g1",
        attempt_no=1,
        status="ok",
        elapsed_ns=2_000_000_000,
        expected_tool=True,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        extra_metrics={"active_gpu_time_ns": 1_800_000_000, "gpu_complete": True},
        parent_context=req.telemetry_parent,
    )

    # Attempt 2: Incomplete GPU measurement (gpu_complete=False, gpu_missing_reason="insufficient_samples", gpu_ns=0)
    store.record_model_started(
        "sess-s4b",
        role="local",
        turn_id="t-g2",
        model_call_id="mc-g2",
        attempt_no=1,
        model_input={},
        sent_http_json={},
        parent_context=req.telemetry_parent,
    )
    store.record_model_finished(
        "sess-s4b",
        role="local",
        turn_id="t-g2",
        model_call_id="mc-g2",
        attempt_no=1,
        status="ok",
        elapsed_ns=2_000_000_000,
        expected_tool=True,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        extra_metrics={
            "active_gpu_time_ns": 0,
            "gpu_ns": 0,
            "gpu_complete": False,
            "gpu_missing_reason": "insufficient_samples",
        },
        parent_context=req.telemetry_parent,
    )
    store.finish_request(req.request_id, outcome="completed")

    bdir = tmp_path / "bundle_s4b"
    export_strict_v2_replay_bundle_from_journal(
        store,
        output_dir=bdir,
        scope_keys=[("session", "sess-s4b")],
        bundle_id="bundle-cp02-s4b",
        manifest_extra=_make_manifest_extra(),
    )
    _checkpoint_and_unlink_sqlite(db_path, engine)

    events = json.loads((bdir / "events.json").read_text(encoding="utf-8"))
    mdvs = json.loads((bdir / "model_dispatch_validations.json").read_text(encoding="utf-8"))

    # 1. Group I (I-13)
    i13_obs = build_gpu_observations_from_model_events(events)
    i13_gpu = summarize_cycle_gpu_costs(i13_obs, rate_usd_per_hour=0.50)["overall"]

    # 2. Group U (U-P12)
    up12_ov = compute_operator_overview_from_bundle(bdir, env="eval", gpu_hourly_rate_usd=0.50)

    # 3. Group E (E-F14)
    tid = "e2e/work/gpu_honesty"
    thash = hashlib.sha256(tid.encode()).hexdigest()
    sched = _make_strict_321_schedule({tid: 1}, ())
    man = build_reproducible_manifest(
        run_id="cp-o2-s4b",
        portion="minimum",
        modes=["e2e"],
        selected_leaves=[{"test_id": tid, "variant": "default", "test_hash": thash, "mode": "e2e"}],
        dataset_hash="e" * 64,
        role_prompt_hashes={"local": "2" * 64},
        build_profile=get_build_profile("qwen38-27b"),
        gpu_hourly_rate_usd=0.50,
        repeat_schedule_spec=sched,
    )
    obs_rec = {
        "test_id": tid,
        "test_hash": thash,
        "variant": "default",
        "repeat": 1,
        "seed": deterministic_seed(tid, 1),
        "kind": "e2e",
        "session_id": "sess-s4b",
        "events": events,
        "model_dispatch_validations": mdvs,
        "metric_observations": [{"metric": "e2e", "status": "pass"}],
    }
    ef14_sum = recompute_reproducible_summary(
        man,
        [obs_rec],
        gpu_hourly_rate_usd=0.50,
        schema_version=2,
        model_dispatch_validations=mdvs,
    )
    ef14_gpu = ef14_sum["cost_and_latency"]["cycle"]["gpu"]

    # ALL THREE MUST AGREE: 1/2 measured, 1.8 GPU-s measured lower bound, total_cost_usd = None!
    assert i13_gpu["measured_count"] == 1 and i13_gpu["total_attempts"] == 2
    assert i13_gpu["known_gpu_seconds"] == pytest.approx(1.8)
    assert i13_gpu["total_cost_usd"] is None

    assert up12_ov.gpu_and_cost["measured_attempts"] == 1
    assert up12_ov.gpu_and_cost["total_physical_sends"] == 2
    assert up12_ov.gpu_and_cost["measured_gpu_seconds_lower_bound"] == pytest.approx(1.8)
    assert up12_ov.gpu_and_cost["total_cost_usd"] is None

    # STRICT assertion on E-F14 parity (catches Peer Bug #2 until Group E lands fix!)
    assert ef14_gpu["gpu_coverage"]["measured_sends"] == i13_gpu["measured_count"] == 1
    assert ef14_gpu["gpu_coverage"]["total_sends"] == i13_gpu["total_attempts"] == 2
    assert ef14_gpu["measured_gpu_seconds"] == pytest.approx(1.8)
    assert ef14_gpu["total_cost_usd"] is None


# ---------------------------------------------------------------------------
# Scenario 4c: End-to-End Mini O-06 (3/2/1 + I-13 + E-F14 + E-F15) -> O-07
# Full Pipeline Reconciliation, Shuffled Determinism, Zero Leaks, Post-Wipe
# Evidence Pointer Resolution
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cp_o2_scenario_4c_mini_o06_to_o07_end_to_end_reconciliation(tmp_path: Path) -> None:
    """CP-O2 Scenario 4c: Full mini O-06 3/2/1 -> E-F14 -> O-07 Markdown + audit + shuffle invariance + zero leaks + post-wipe evidence pointers."""
    run_dir = tmp_path / "mini_o06_run"
    bundles_root = run_dir / "bundles"
    run_dir.mkdir(parents=True)
    bundles_root.mkdir(parents=True)

    # --- 1. Produce real E-F15 strict v2 O-04 bundles from SQLite, anchor them, then DELETE SQLite! ---
    stand_db = tmp_path / "s4c_stand.sqlite"
    engine = create_sqlite_engine(f"sqlite:///{stand_db}")
    create_schema(engine)
    clk = StepScenarioClock(start=datetime(2026, 10, 27, 12, 0, 0, tzinfo=UTC), step_s=2)
    s4c_telemetry = TelemetryRecorder(env="eval", enabled=True, span_exporter=InMemorySpanExporter())
    store = JournalStore(engine, env="eval", series_id="cp-o2-s4c", telemetry=s4c_telemetry)

    # Session A: passing task WITH recoverable format failure on turn 1 (O-07-T05!)
    # Turn 1: schema failure (mc-rec-1), Turn 2: valid reply (mc-rec-2, complete 1.8 GPU-s)
    store.open_session("sess-rec-t1", mode="work", ts=clk(), clock_source="scenario_clock", env="eval")
    req_rec = store.start_request(
        scope_kind="session",
        scope_id="sess-rec-t1",
        request_kind="work_prompt",
        request_id="req-rec-t1",
        ts=clk(),
        clock_source="scenario_clock",
        env="eval",
    )
    store.record_model_started(
        "sess-rec-t1",
        role="local",
        turn_id="t-rec-1",
        model_call_id="mc-rec-1",
        attempt_no=1,
        model_input={},
        sent_http_json={},
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_rec.telemetry_parent,
    )
    store.record_model_finished(
        "sess-rec-t1",
        role="local",
        turn_id="t-rec-1",
        model_call_id="mc-rec-1",
        attempt_no=1,
        status="ok",
        elapsed_ns=800_000_000,
        expected_tool=True,
        format_valid=None,
        extra_metrics={"active_gpu_time_ns": 1_800_000_000, "gpu_complete": True, "ttft_ns": 50_000_000},
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_rec.telemetry_parent,
    )
    store.record_tool_rejected(
        "sess-rec-t1",
        call_id="c-rec-bad",
        name="host.now_resources",
        args={"bad_arg": 1},
        reason="invalid_args",
        format_valid=False,
        fmt_json=True,
        fmt_schema=False,
        role="local",
        turn_id="t-rec-1",
        model_call_id="mc-rec-1",
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_rec.telemetry_parent,
    )
    store.record_model_started(
        "sess-rec-t1",
        role="local",
        turn_id="t-rec-2",
        model_call_id="mc-rec-2",
        attempt_no=1,
        model_input={},
        sent_http_json={},
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_rec.telemetry_parent,
    )
    store.record_model_finished(
        "sess-rec-t1",
        role="local",
        turn_id="t-rec-2",
        model_call_id="mc-rec-2",
        attempt_no=1,
        status="ok",
        elapsed_ns=900_000_000,
        expected_tool=True,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        extra_metrics={"active_gpu_time_ns": 1_800_000_000, "gpu_complete": True, "ttft_ns": 45_000_000},
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_rec.telemetry_parent,
    )
    store.record_tool_finished(
        "sess-rec-t1",
        call_id="c-rec-ok",
        name="host.now_resources",
        args={},
        outcome="ok",
        result={
            "data": [{"cpu_pct": 16.0}],
            "observed_at": "2026-10-27T12:00:10Z",
            "warnings": [],
            "truncated": False,
        },
        role="local",
        turn_id="t-rec-2",
        model_call_id="mc-rec-2",
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_rec.telemetry_parent,
    )
    store.finish_request(req_rec.request_id, outcome="completed", ts=clk(), clock_source="scenario_clock")

    # Session B: task with incomplete GPU measurement (gpu_complete=False, gpu_missing_reason="insufficient_samples")
    store.open_session("sess-inc-gpu", mode="work", ts=clk(), clock_source="scenario_clock", env="eval")
    req_gpu = store.start_request(
        scope_kind="session",
        scope_id="sess-inc-gpu",
        request_kind="work_prompt",
        request_id="req-inc-gpu",
        ts=clk(),
        clock_source="scenario_clock",
        env="eval",
    )
    store.record_model_started(
        "sess-inc-gpu",
        role="local",
        turn_id="t-gpu-1",
        model_call_id="mc-gpu-inc",
        attempt_no=1,
        model_input={},
        sent_http_json={},
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_gpu.telemetry_parent,
    )
    store.record_model_finished(
        "sess-inc-gpu",
        role="local",
        turn_id="t-gpu-1",
        model_call_id="mc-gpu-inc",
        attempt_no=1,
        status="ok",
        elapsed_ns=700_000_000,
        expected_tool=True,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        extra_metrics={
            "active_gpu_time_ns": 0,
            "gpu_ns": 0,
            "gpu_complete": False,
            "gpu_missing_reason": "insufficient_samples",
            "ttft_ns": 48_000_000,
        },
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_gpu.telemetry_parent,
    )
    store.record_tool_finished(
        "sess-inc-gpu",
        call_id="c-gpu-ok",
        name="host.now_resources",
        args={},
        outcome="ok",
        result={
            "data": [{"cpu_pct": 19.0}],
            "observed_at": "2026-10-27T12:00:25Z",
            "warnings": [],
            "truncated": False,
        },
        role="local",
        turn_id="t-gpu-1",
        model_call_id="mc-gpu-inc",
        ts=clk(),
        clock_source="scenario_clock",
        parent_context=req_gpu.telemetry_parent,
    )
    store.finish_request(req_gpu.request_id, outcome="completed", ts=clk(), clock_source="scenario_clock")

    bdir_rec = bundles_root / "bundle_rec_t1"
    exp_rec = export_strict_v2_replay_bundle_from_journal(
        store,
        output_dir=bdir_rec,
        scope_keys=[("session", "sess-rec-t1")],
        bundle_id="bundle-s4c-rec-t1",
        manifest_extra=_make_manifest_extra(),
    )
    bdir_gpu = bundles_root / "bundle_inc_gpu"
    exp_gpu = export_strict_v2_replay_bundle_from_journal(
        store,
        output_dir=bdir_gpu,
        scope_keys=[("session", "sess-inc-gpu")],
        bundle_id="bundle-s4c-inc-gpu",
        manifest_extra=_make_manifest_extra(),
    )
    bdir_all = bundles_root / "bundle_s4c_all"
    exp_all = export_strict_v2_replay_bundle_from_journal(
        store,
        output_dir=bdir_all,
        scope_keys=None,
        bundle_id="bundle-s4c-all",
        manifest_extra=_make_manifest_extra(),
    )

    anchors_file = run_dir / "bundle_anchors.json"
    anchor = (
        BundleRegistryAnchor()
        .with_anchor("bundle-s4c-rec-t1", exp_rec.inventory_sha256)
        .with_anchor("bundle-s4c-inc-gpu", exp_gpu.inventory_sha256)
        .with_anchor("bundle-s4c-all", exp_all.inventory_sha256)
    )
    anchor.save(anchors_file)

    # Physically delete SQLite BEFORE O-06 summary / O-07 rendering / evidence resolution!
    _checkpoint_and_unlink_sqlite(stand_db, engine)
    s4c_telemetry.shutdown()

    # Verify surviving bundles pass Group O verification with external anchor
    for bd in (bdir_rec, bdir_gpu, bdir_all):
        v = load_and_verify_replay_bundle(bd, registry_anchor=BundleRegistryAnchor.load(anchors_file))
        assert v.ok is True and v.full_replay_verified is True

    evs_rec = json.loads((bdir_rec / "events.json").read_text(encoding="utf-8"))
    mdv_rec = json.loads((bdir_rec / "model_dispatch_validations.json").read_text(encoding="utf-8"))
    evs_gpu = json.loads((bdir_gpu / "events.json").read_text(encoding="utf-8"))
    mdv_gpu = json.loads((bdir_gpu / "model_dispatch_validations.json").read_text(encoding="utf-8"))
    evs_all = json.loads((bdir_all / "events.json").read_text(encoding="utf-8"))
    mdv_all = json.loads((bdir_all / "model_dispatch_validations.json").read_text(encoding="utf-8"))

    # --- 2. Build realistic mini O-06 3/2/1 run directory ---
    tid_flip = "e2e/work/cp_o2_flip_3x"
    tid_recover = "e2e/work/cp_o2_recover_2x"
    tid_chain = "e2e/work/cp_o2_chain_1x"
    tid_gpu = "e2e/work/cp_o2_inc_gpu_1x"

    repeats_map = {
        tid_flip: 3,
        tid_recover: 2,
        tid_chain: 1,
        tid_gpu: 1,
    }
    promoted = (tid_flip,)
    sched_spec = _make_strict_321_schedule(repeats_map, promoted)

    hashes = {tid: hashlib.sha256(f"{tid}:v0.5".encode()).hexdigest() for tid in repeats_map}
    selected_leaves = [
        {"test_id": tid, "variant": "default", "test_hash": hashes[tid], "mode": "e2e"} for tid in repeats_map
    ]
    profile_27b = get_build_profile("qwen38-27b")
    manifest = build_reproducible_manifest(
        run_id="cp-o2-mini-o06",
        portion="minimum",
        modes=["e2e"],
        selected_leaves=selected_leaves,
        dataset_hash="a" * 64,
        role_prompt_hashes={
            "orchestrator": "1" * 64,
            "local": "2" * 64,
            "inspector": "3" * 64,
            "curator": "4" * 64,
        },
        build_profile=profile_27b,
        gpu_hourly_rate_usd=0.50,
        repeat_schedule_spec=sched_spec,
    )
    (run_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    rub = "judge-local-answer"
    rub_hash = hash_rubric(rub)
    instr_hash = hash_judge_instruction()
    rub_keys = sorted(ALL_RUBRICS[rub].keys(), key=int)

    def _make_verdict(*, passed: bool, failed_nums: set[int] | None = None) -> dict[str, Any]:
        failed = failed_nums or set()
        crits = [
            {
                "number": int(k),
                "met": (int(k) not in failed) if not passed else True,
                "basis": "Нарушение критерия точности фактов."
                if (not passed and int(k) in failed)
                else "Критерий выполнен.",
            }
            for k in rub_keys
        ]
        return {
            "rubric": rub,
            "rubric_hash": rub_hash,
            "instruction_hash": instr_hash,
            "status": "pass" if passed else "fail",
            "verdict": "зачёт" if passed else "незачёт",
            "criteria": crits,
            "expected_criteria": dict(ALL_RUBRICS[rub]),
            "candidate": "CPU 18.5%, RAM 44.0% на web-01." if passed else "Ошибочная сводка без метрик.",
            "request": "Проверь CPU на web-01.",
        }

    # Observations covering ALL required Scenario 4 failure & variance shapes:
    obs_records: list[dict[str, Any]] = [
        # 2a. 3x test with repeat flip (pass, fail [multi-criterion], pass)
        {
            "test_id": tid_flip,
            "test_hash": hashes[tid_flip],
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid_flip, 1),
            "kind": "e2e",
            "session_id": "sess-flip-r1",
            "judge_status": "pass",
            "judge_results": {rub: _make_verdict(passed=True)},
            "metric_observations": [{"metric": "e2e", "status": "pass"}],
        },
        {
            "test_id": tid_flip,
            "test_hash": hashes[tid_flip],
            "variant": "default",
            "repeat": 2,
            "seed": deterministic_seed(tid_flip, 2),
            "kind": "e2e",
            "session_id": "sess-flip-r2",
            "judge_status": "fail",
            "judge_results": {
                rub: _make_verdict(passed=False, failed_nums={int(rub_keys[0]), int(rub_keys[1])})
            },
            "metric_observations": [{"metric": "e2e", "status": "fail", "reason": "judge_fail"}],
        },
        {
            "test_id": tid_flip,
            "test_hash": hashes[tid_flip],
            "variant": "default",
            "repeat": 3,
            "seed": deterministic_seed(tid_flip, 3),
            "kind": "e2e",
            "session_id": "sess-flip-r3",
            "judge_status": "pass",
            "judge_results": {rub: _make_verdict(passed=True)},
            "metric_observations": [{"metric": "e2e", "status": "pass"}],
        },
        # 2b. Passing task (2x) with recoverable format failure on turn 1 backed by real surviving E-F15 bundle!
        {
            "test_id": tid_recover,
            "test_hash": hashes[tid_recover],
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid_recover, 1),
            "kind": "e2e",
            "session_id": "sess-rec-t1",
            "replay_bundle_path": str(bdir_rec),
            "replay_bundle_inventory_sha256": exp_rec.inventory_sha256,
            "events": evs_rec,
            "model_dispatch_validations": mdv_rec,
            "judge_status": "pass",
            "judge_results": {rub: _make_verdict(passed=True)},
            "metric_observations": [{"metric": "e2e", "status": "pass"}],
        },
        {
            "test_id": tid_recover,
            "test_hash": hashes[tid_recover],
            "variant": "default",
            "repeat": 2,
            "seed": deterministic_seed(tid_recover, 2),
            "kind": "e2e",
            "session_id": "sess-rec-t2",
            "judge_status": "pass",
            "judge_results": {rub: _make_verdict(passed=True)},
            "metric_observations": [{"metric": "e2e", "status": "pass"}],
        },
        # 2c. Multi-tact chain failing before required reply (first_divergence recorded, 0 judge calls!)
        {
            "test_id": tid_chain,
            "test_hash": hashes[tid_chain],
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid_chain, 1),
            "kind": "e2e",
            "session_id": "sess-chain-r1",
            "judge_status": "not_required",
            "judge_results": {},
            "first_divergence": {
                "tact": 2,
                "reason": "stopped_before_required_reply",
                "expected": "answer-user",
                "actual": "stopped",
            },
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "fail", "reason": "stopped_before_required_reply"},
                {"metric": "e2e", "status": "fail", "reason": "chain_diverged_before_reply"},
            ],
        },
        # 2d. Task with incomplete GPU measurement backed by real surviving E-F15 bundle!
        {
            "test_id": tid_gpu,
            "test_hash": hashes[tid_gpu],
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid_gpu, 1),
            "kind": "e2e",
            "session_id": "sess-inc-gpu",
            "replay_bundle_path": str(bdir_gpu),
            "replay_bundle_inventory_sha256": exp_gpu.inventory_sha256,
            "events": evs_gpu,
            "model_dispatch_validations": mdv_gpu,
            "judge_status": "pass",
            "judge_results": {rub: _make_verdict(passed=True)},
            "metric_observations": [{"metric": "e2e", "status": "pass"}],
        },
        # 2e. System check outcome (system pass)
        {
            "test_id": "system/cp-o2/smoke",
            "test_hash": "9" * 64,
            "variant": "A",
            "repeat": 1,
            "kind": "system",
            "system_outcome": {
                "test_id": "system/cp-o2/smoke",
                "test_hash": "9" * 64,
                "variant": "A",
                "repeat": 1,
                "status": "pass",
                "reason": None,
            },
        },
    ]

    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in obs_records) + "\n",
        encoding="utf-8",
    )

    # --- 3. E-F14 Plan-vs-Fact SQLite Audit, R1 Manual Verification Ledger -> O-07 Audit, Release Canary ---
    plan_entries = [
        {
            "test_id": tid,
            "variant": "default",
            "repeat": r,
            "test_hash": hashes[tid],
            "seed": deterministic_seed(tid, r),
        }
        for tid, reps in repeats_map.items()
        for r in range(1, reps + 1)
    ]
    pvf = audit_plan_vs_fact_sqlite(plan_entries, obs_records, run_id="cp-o2-mini-o06")
    assert len(pvf.matched_scheduled) == 7
    assert pvf.planned_count == 7
    assert pvf.fact_count == 7
    assert pvf.missing_scheduled == ()
    assert pvf.extra_unscheduled == ()
    assert pvf.conflicts == ()

    r1_ledger = export_first_pass_manual_verification_ledger(run_dir)
    r1_audit = audit_r1_manual_verification_by_key(
        r1_ledger["entries"],
        r1_ledger["entries"],
    )
    assert r1_audit.expected_total == len(r1_ledger["entries"]) == 3
    assert r1_audit.verified_unique == 0
    assert r1_audit.complete is False
    assert r1_audit.coverage_fraction == "0/3"

    canary_res = evaluate_release_canary(
        run_dir,
        tests_dir=TESTS_DIR,
        clean_install_audit=_clean_install_audit_dict(),
        residual_install_audit=_residual_install_audit_dict(),
        use_default_group_h_inventory=True,
        o06_strict=True,
        write_summary=False,
    )
    # Mini run only has 1/40 mandatory system variants -> MUST honestly flag canary_incomplete=True!
    assert canary_res["canary_incomplete"] is True
    assert canary_res["coverage_status"] == "partial"

    # --- 4. E-F14 ingest_observations + recompute_reproducible_summary -> O-07 extract/render/verify ---
    ingested = ingest_observations(obs_records)
    assert not ingested.conflicts
    summary = recompute_reproducible_summary(
        run_dir,
        obs_records,
        gpu_hourly_rate_usd=0.50,
        schema_version=2,
        model_dispatch_validations=mdv_all,
    )

    inventory = extract_failure_inventory(
        obs_records,
        cycle_id="cp-o2-mini-o06",
        model_dispatch_validations=mdv_all,
        schema_version=2,
    )
    # Verify O-07 extracted ALL 3 key failure/variance shapes:
    # (1) 3x flip repeat-2 multi-criterion judge failure,
    # (2) passing task with recoverable turn-1 fmt-schema failure (O-07-T05!),
    # (3) multi-tact chain failure before reply with 0 judge calls (O-07-T05!).
    assert any(d.unit_key.test_id == tid_flip for d in inventory.documents)
    assert any(
        d.unit_key.test_id == tid_recover and any(f.fact_key.metric == "fmt-schema" for f in d.facts)
        for d in inventory.documents
    )
    assert any(d.unit_key.test_id == tid_chain for d in inventory.documents)
    # Verify recoverable turn-1 format failure evidence ref carries event_id, seq, trace_id, span_id, bundle_sha256!
    rec_doc = next(d for d in inventory.documents if d.unit_key.test_id == tid_recover)
    fmt_fact = next(f for f in rec_doc.facts if f.fact_key.metric == "fmt-schema")
    assert len(fmt_fact.evidence) >= 1
    ev_ref = fmt_fact.evidence[0]
    assert ev_ref.event_id is not None
    assert ev_ref.seq is not None
    assert ev_ref.trace_id is not None
    assert ev_ref.span_id is not None
    assert ev_ref.bundle_sha256 == exp_rec.inventory_sha256
    assert ev_ref.bundle_ref == "bundle_rec_t1"

    out_dir_a = tmp_path / "o07_rendered_a"
    render_a = render_o07_bundle(
        output_dir=out_dir_a,
        manifest=manifest,
        summary=summary,
        inventory=inventory,
        r1_audit=r1_audit,
        enforce_leak_check=True,
        raw_secrets=(CANON_SSH_KEY,),
    )
    audit_a = verify_rendered_o07_bundle(
        out_dir_a,
        inventory=inventory,
        summary=summary,
        r1_audit=r1_audit,
    )
    assert audit_a.ok is True, f"O-07 render verification failed: {audit_a.errors}"

    # --- 5. Shuffled input order MUST produce BYTE-IDENTICAL Markdown output across ALL files! ---
    shuffled_records = list(reversed(obs_records))
    summary_shuf = recompute_reproducible_summary(
        run_dir,
        shuffled_records,
        gpu_hourly_rate_usd=0.50,
        schema_version=2,
        model_dispatch_validations=list(reversed(mdv_all)),
    )
    inv_shuf = extract_failure_inventory(
        shuffled_records,
        cycle_id="cp-o2-mini-o06",
        model_dispatch_validations=list(reversed(mdv_all)),
        schema_version=2,
    )
    out_dir_b = tmp_path / "o07_rendered_b"
    render_o07_bundle(
        output_dir=out_dir_b,
        manifest=manifest,
        summary=summary_shuf,
        inventory=inv_shuf,
        r1_audit=r1_audit,
        enforce_leak_check=True,
        raw_secrets=(CANON_SSH_KEY,),
    )
    files_a = sorted(p.relative_to(out_dir_a) for p in out_dir_a.rglob("*.md"))
    files_b = sorted(p.relative_to(out_dir_b) for p in out_dir_b.rglob("*.md"))
    assert files_a == files_b
    for rel in files_a:
        assert (out_dir_a / rel).read_bytes() == (out_dir_b / rel).read_bytes(), (
            f"Order-dependent diff in {rel}"
        )

    # --- 6. Zero secret, SSH key, public IP, raw private path, or client-data leaks across ALL generated files! ---
    private_path_re = re.compile(r"(/Users/|/home/|/root/|/tmp/|/private/var/)")
    for md_path in sorted(out_dir_a.rglob("*.md")):
        content = md_path.read_text(encoding="utf-8")
        assert_no_secrets(content)
        assert not private_path_re.search(content), f"Private host path leaked in {md_path}"
        assert "BEGIN OPENSSH PRIVATE KEY" not in content
        assert "192.0.2." not in content

    # --- 7. Post-SQLite-deletion O-07 case evidence pointer resolves DIRECTLY against surviving E-F15 events.json! ---
    rec_case_md_path = render_a.case_paths[rec_doc.case_id]
    rec_case_md = rec_case_md_path.read_text(encoding="utf-8")
    assert ev_ref.event_id in rec_case_md
    assert ev_ref.trace_id in rec_case_md
    assert ev_ref.bundle_sha256 in rec_case_md
    # Resolve evidence JSON pointer directly against surviving E-F15 bundle events.json (SQLite is GONE!)
    assert not stand_db.exists()
    surviving_events = json.loads((bdir_rec / "events.json").read_text(encoding="utf-8"))
    target_idx = next(i for i, e in enumerate(surviving_events) if e.get("event_id") == ev_ref.event_id)
    ptr_event = resolve_evidence_pointer(surviving_events, f"/{target_idx}/event_id")
    ptr_trace = resolve_evidence_pointer(surviving_events, f"/{target_idx}/trace_id")
    ptr_seq = resolve_evidence_pointer(surviving_events, f"/{target_idx}/seq")
    assert ptr_event.found is True and ptr_event.value == ev_ref.event_id
    assert ptr_trace.found is True and ptr_trace.value == ev_ref.trace_id
    assert ptr_seq.found is True and ptr_seq.value == ev_ref.seq

    # --- 8. Final STRICT cross-group numerical parity checks (I-13 == U-P12 == E-F14 + strict manifest) ---
    i13_gpu = summarize_cycle_gpu_costs(
        build_gpu_observations_from_model_events(evs_all), rate_usd_per_hour=0.50
    )["overall"]
    up12_ov = compute_operator_overview_from_bundle(bdir_all, env="eval", gpu_hourly_rate_usd=0.50)
    assert i13_gpu["measured_count"] == up12_ov.gpu_and_cost["measured_attempts"] == 2
    assert i13_gpu["total_attempts"] == up12_ov.gpu_and_cost["total_physical_sends"] == 3
    assert i13_gpu["known_gpu_seconds"] == pytest.approx(
        up12_ov.gpu_and_cost["measured_gpu_seconds_lower_bound"]
    )
    assert i13_gpu["known_gpu_seconds"] == pytest.approx(3.6)
    assert i13_gpu["total_cost_usd"] is None and up12_ov.gpu_and_cost["total_cost_usd"] is None

    # Strict Peer Bug #2 check: E-F14 cycle GPU summary MUST match I-13 & U-P12 (2/3 measured, 3.6s, total_cost_usd=None)!
    ef14_gpu = summary["cost_and_latency"]["cycle"]["gpu"]
    assert ef14_gpu["gpu_coverage"]["measured_sends"] == i13_gpu["measured_count"] == 2
    assert ef14_gpu["gpu_coverage"]["total_sends"] == i13_gpu["total_attempts"] == 3
    assert ef14_gpu["measured_gpu_seconds"] == pytest.approx(3.6)
    assert ef14_gpu["total_cost_usd"] is None
    # And rendered design_9_4_9_5.md MUST display NULL (not a fabricated dollar figure)!
    design_md = render_a.design_path.read_text(encoding="utf-8")
    assert "NULL (" in design_md

    # Strict Peer Bug #1 check: real E-F14 qwen38-27b manifest MUST pass I-13 strict validator!
    validate_strict_manifest_schedule_and_params(
        manifest,
        expected_model_tag=profile_27b.model_tag,
        expected_candidate_id="qwen38-27b",
        expected_repeat_schedule="3-2-1",
        expected_repeat_schedule_hash=sched_spec.repeat_schedule_hash,
        expected_promoted_to_3x=promoted,
        expected_repeats_by_test_id=repeats_map,
        require_positive_temperature=True,
    )

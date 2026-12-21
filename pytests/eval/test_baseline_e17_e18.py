"""Offline acceptance & regression tests for Phase E-F07 Stage 1 (E17, E18, F07-T01..T12 & CP2/CP3 fixes).

100% deterministic and offline: zero L40/Ollama connections, zero SSH calls, zero live Codex calls.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from pytests.eval.conftest import resolve_maybe_awaitable
from stackhand.eval.baseline_cycle import (
    STAGE_EXECUTION_ORDER,
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    BaselineExecutionItem,
    CompatibilityBlockedError,
    GpuIntervalSample,
    GpuSamplerHook,
    ResumeCompatibilityError,
    StandExecutionConfig,
    StaticFakeGpuSampler,
    audit_first_pass_manual_verification,
    build_baseline_cycle_plan,
    build_baseline_stage_executor,
    build_default_attempt_client_factory,
    build_live_manifest_spec_factory,
    build_node_isolate_executor,
    check_pair_compatibility_for_low_mode,
    check_single_digest_series_integrity,
    deterministic_seed,
    open_optional_hardware_gpu_sampler,
    verify_candidate_provenance,
    verify_i10_long_context,
)
from stackhand.eval.chains_runner import list_chain_variants, run_chain_variant
from stackhand.eval.cli import main as eval_cli_main
from stackhand.eval.judge import (
    ALL_RUBRICS,
    FakeJudgeClient,
    JudgeInputSecurityError,
    JudgeManifestConfig,
    attach_server_passport_to_material,
    build_judge_messages,
    build_server_passport,
    hash_rubric,
)
from stackhand.eval.release_gate import (
    CANONICAL_KT4_ROLES,
    EMPTY_INTERSECTION_MESSAGE,
    build_adr008_evidence_package,
    compare_e18_cycles,
    evaluate_install_failure_canary_gate,
    evaluate_release_canary,
    extract_kt4_role_budgets,
    propose_section_82_experiments,
    recompute_e18_summary,
    record_author_decision,
    render_adr008_evidence_markdown,
)
from stackhand.eval.results import (
    build_reproducible_manifest,
    load_stand_image_identities,
    recompute_reproducible_summary,
    reconcile_chain_report_with_judge,
)
from stackhand.eval.runner import compute_dataset_hash, load_role_prompts
from stackhand.eval.stand_provision import (
    STAND_HOST_NAMES,
    load_stand_topology,
    render_host_provision_script,
)
from stackhand.handles.acceptance import toolkit_owned_file_inventory
from stackhand.inference.baseline import compute_baseline_latency
from stackhand.inference.profiles import (
    QWEN36_35B_A3B_PROFILE,
    QWEN36_35B_A3B_R38_PROFILE,
    QWEN38_27B_PROFILE,
    RunBuildIdentity,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = REPO_ROOT / "docs" / "canon" / "prompts"
STAND_REPORTS_DIR = REPO_ROOT / "models" / "inference" / "stand_reports"
TOPOLOGY_PATH = REPO_ROOT / "infra" / "topology.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _pass_verdict_text(rubric: str) -> str:
    crits = ALL_RUBRICS[rubric]
    lines = [f"{num}. выполнен — подтверждено материалом стенда ({num})." for num in sorted(crits, key=int)]
    lines.append("Итог по рубрике: зачёт")
    return "\n".join(lines)


def _fail_verdict_text(rubric: str, failed_num: int = 1) -> str:
    crits = ALL_RUBRICS[rubric]
    lines = []
    for num in sorted(crits, key=int):
        if int(num) == failed_num:
            lines.append(f"{num}. не выполнен — расхождение с эталонными данными.")
        else:
            lines.append(f"{num}. выполнен — подтверждено материалом.")
    lines.append("Итог по рубрике: незачёт")
    return "\n".join(lines)


class _RecordingJudgeClient:
    """Thread-safe deterministic offline judge client recording exact user_json payloads."""

    def __init__(self, *, fail_on_substring: str | None = None, cli_version: str = "0.172.0") -> None:
        self._fail_sub = fail_on_substring
        self._cli_version = cli_version
        self.calls: list[dict[str, Any]] = []

    def manifest_config(self) -> JudgeManifestConfig:
        return JudgeManifestConfig(codex_cli_version=self._cli_version)

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Any,
    ):
        self.calls.append({"rubric": rubric, "user_json": user_json, "parsed": json.loads(user_json)})
        crits = expected_criteria if isinstance(expected_criteria, dict) and expected_criteria else ALL_RUBRICS[rubric]
        if self._fail_sub and self._fail_sub in user_json:
            fail_num = 3 if "3" in crits else int(min(crits, key=int))
            lines = [
                f"{num}. не выполнен — расхождение с эталонными данными."
                if int(num) == fail_num
                else f"{num}. выполнен — подтверждено материалом."
                for num in sorted(crits, key=int)
            ]
            lines.append("Итог по рубрике: незачёт")
            raw = "\n".join(lines)
        else:
            lines = [
                f"{num}. выполнен — подтверждено материалом стенда ({num})."
                for num in sorted(crits, key=int)
            ]
            lines.append("Итог по рубрике: зачёт")
            raw = "\n".join(lines)
        return FakeJudgeClient([raw], codex_cli_version=self._cli_version).evaluate(
            rubric=rubric,
            system_prompt=system_prompt,
            user_json=user_json,
            expected_criteria=expected_criteria,
        )


def _make_model_finished_event(
    *,
    event_id: str,
    session_id: str,
    seq: int,
    role: str,
    model_call_id: str,
    ts: str,
    elapsed_ns: int = 2_000_000_000,
    input_tokens: int = 1200,
    output_tokens: int = 180,
    fmt_json: bool = True,
    fmt_schema: bool = True,
    gpu_ns: int | None = None,
    gpu_source: str | None = None,
    digest: str | None = None,
    model_tag: str = "stackhand-qwen38-27b:q8",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "ok",
        "elapsed_ns": elapsed_ns,
        "expected_tool": True,
        "format_valid": fmt_json and fmt_schema,
        "fmt_json": fmt_json,
        "fmt_schema": fmt_schema,
        "executed": fmt_json and fmt_schema,
        "model": model_tag,
        "prompt_eval_count": input_tokens,
        "input_tokens": input_tokens,
        "input_length": input_tokens * 4,
        "eval_count": output_tokens,
        "total_duration": int(elapsed_ns * 0.9),
        "prompt_eval_duration": int(elapsed_ns * 0.3),
        "eval_duration": int(elapsed_ns * 0.5),
        "load_duration": 1_000_000,
    }
    if gpu_ns is not None:
        payload["gpu_ns"] = gpu_ns
        payload["gpu_time_ns"] = gpu_ns
        payload["gpu_time_source"] = gpu_source or "nvidia_smi_l40_100ms"
        payload["gpu_measurement_source"] = gpu_source or "nvidia_smi_l40_100ms"
    if digest is not None:
        payload["runtime_tag_digest"] = digest
    return {
        "event_id": event_id,
        "scope_kind": "session",
        "scope_id": session_id,
        "seq": seq,
        "ts": ts,
        "kind": "model.finished",
        "role": role,
        "turn_id": f"turn-{seq}",
        "model_call_id": model_call_id,
        "attempt_no": 1,
        "is_fixture": False,
        "payload": payload,
    }


def _make_minimal_work_session_events(
    *,
    session_id: str,
    total_duration_s: float,
    gpu_ns_per_call: int | None = 1_800_000_000,
    digest: str = "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
    model_tag: str = "stackhand-qwen38-27b:q8",
    call_count: int = 4,
    include_user_wait_s: float = 0.0,
) -> list[dict[str, Any]]:
    """Build deterministic minimal (4-call, 1-handle) or typical (5-7 call) work session events."""
    from datetime import UTC, datetime, timedelta

    t0 = datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)

    def _iso(offset_s: float) -> str:
        return (t0 + timedelta(seconds=offset_s)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    events: list[dict[str, Any]] = []
    seq = 1
    events.append(
        {
            "event_id": f"{session_id}-open",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": seq,
            "ts": _iso(0.0),
            "kind": "session.opened",
            "payload": {"mode": "work"},
        }
    )
    seq += 1
    events.append(
        {
            "event_id": f"{session_id}-u1",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": seq,
            "ts": _iso(0.0),
            "kind": "message",
            "payload": {"public_kind": "message", "speaker": "user", "text": "Сколько места на srv-1c?"},
        }
    )
    seq += 1
    events.append(
        {
            "event_id": f"{session_id}-ag1",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": seq,
            "ts": _iso(1.0),
            "kind": "agent.started",
            "role": "local",
            "payload": {"server": "srv-1c"},
        }
    )
    seq += 1
    events.append(
        {
            "event_id": f"{session_id}-h1",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": seq,
            "ts": _iso(2.0),
            "kind": "tool.finished",
            "role": "local",
            "model_call_id": f"{session_id}-mc2",
            "payload": {"name": "host.volumes_usage", "executed": True, "outcome": "ok"},
        }
    )
    seq += 1
    per_call_s = total_duration_s / max(1, call_count)
    for c_idx in range(1, call_count + 1):
        role = "orchestrator" if c_idx in (1, call_count) else "local"
        events.append(
            _make_model_finished_event(
                event_id=f"{session_id}-mf{c_idx}",
                session_id=session_id,
                seq=seq,
                role=role,
                model_call_id=f"{session_id}-mc{c_idx}",
                ts=_iso(c_idx * per_call_s),
                elapsed_ns=int(per_call_s * 1e9),
                gpu_ns=gpu_ns_per_call,
                digest=digest,
                model_tag=model_tag,
            )
        )
        seq += 1

    ans_offset = total_duration_s
    events.append(
        {
            "event_id": f"{session_id}-a1",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": seq,
            "ts": _iso(ans_offset),
            "kind": "message",
            "payload": {"public_kind": "message", "speaker": "assistant", "text": "На srv-1c свободно 90G."},
        }
    )
    seq += 1
    close_offset = ans_offset
    if include_user_wait_s > 0.0:
        close_offset += include_user_wait_s
        events.append(
            {
                "event_id": f"{session_id}-u2",
                "scope_kind": "session",
                "scope_id": session_id,
                "seq": seq,
                "ts": _iso(close_offset),
                "kind": "message",
                "payload": {"public_kind": "message", "speaker": "user", "text": "Спасибо"},
            }
        )
        seq += 1
        close_offset += 1.0
    events.append(
        {
            "event_id": f"{session_id}-close",
            "scope_kind": "session",
            "scope_id": session_id,
            "seq": seq,
            "ts": _iso(close_offset),
            "kind": "session.closed",
            "payload": {"reason": "completed"},
        }
    )
    return events


def _write_synthetic_cycle_dir(
    run_dir: Path,
    *,
    run_id: str,
    candidate_id: str = "qwen38-27b",
    digest: str = "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
    records: list[dict[str, Any]],
    rubric_hash_overrides: dict[str, str] | None = None,
    prompt_hashes_override: dict[str, str] | None = None,
    gpu_hourly_rate_usd: float = 0.50,
) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    _, default_prompts = load_role_prompts(PROMPTS_DIR)
    prompts = dict(prompt_hashes_override or default_prompts)
    prof = QWEN38_27B_PROFILE if candidate_id == "qwen38-27b" else QWEN36_35B_A3B_R38_PROFILE
    build = RunBuildIdentity.from_profile(prof, seed=1, runtime_tag_digest=digest)
    model_block = build.manifest_dict()
    model_block["name"] = prof.display_name
    model_block["version"] = prof.model_tag
    model_block["display_name"] = prof.display_name

    j_cfg = JudgeManifestConfig(codex_cli_version="0.172.0")
    j_dict = j_cfg.to_dict()
    if rubric_hash_overrides:
        j_dict["rubric_hashes"].update(rubric_hash_overrides)

    leaves: dict[str, dict[str, Any]] = {}
    seeds: dict[str, dict[str, int]] = {}
    for rec in records:
        tid = rec.get("test_id")
        if not tid:
            continue
        leaves.setdefault(
            tid,
            {
                "test_id": tid,
                "test_hash": rec.get("test_hash"),
                "kind": rec.get("kind", "node-isolate"),
                "applicable_variants": [],
            },
        )
        var = str(rec.get("variant") or "default")
        if var not in leaves[tid]["applicable_variants"]:
            leaves[tid]["applicable_variants"].append(var)
        if rec.get("seed") is not None and rec.get("repeat") is not None:
            seeds.setdefault(tid, {})[str(rec["repeat"])] = int(rec["seed"])

    manifest = build_reproducible_manifest(
        run_id=run_id,
        portion="minimum",
        modes=["node-isolate", "e2e"],
        selected_leaves=list(leaves.values()),
        repeats=max((int(r.get("repeat") or 1) for r in records), default=1),
        seeds=seeds,
        dataset_hash=compute_dataset_hash(TESTS_DIR),
        role_prompt_hashes=prompts,
        model=model_block,
        build_identity=build,
        build_profile=prof,
        sandbox_images=load_stand_image_identities(),
        judge_config=j_dict,
        gpu_hourly_rate_usd=gpu_hourly_rate_usd,
    )
    (run_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (run_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else ""),
        encoding="utf-8",
    )
    recompute_e18_summary(run_dir, gpu_hourly_rate_usd=gpu_hourly_rate_usd, write=True)
    return run_dir


# ---------------------------------------------------------------------------
# CP2/CP3 Hardening Regression Tests
# ---------------------------------------------------------------------------


def test_cp2_stand_provision_enforces_0644_on_50_cloud_init_conf() -> None:
    """CP2/CP3 Fix #1: all 6 stand host provision scripts enforce 0644 on 50-cloud-init.conf."""
    topo = load_stand_topology(TOPOLOGY_PATH)
    expected_cmd = "if [ -f /etc/ssh/sshd_config.d/50-cloud-init.conf ]; then chmod 0644 /etc/ssh/sshd_config.d/50-cloud-init.conf; fi"
    for host_name in STAND_HOST_NAMES:
        script = render_host_provision_script(host_name, topo)
        assert expected_cmd in script, f"Missing 50-cloud-init.conf chmod 0644 fix for {host_name}"


def test_cp3_judge_orch_report_includes_server_passport_and_strips_secrets(tmp_path: Path) -> None:
    """CP2/CP3 Fix #2: judge-orch-report Материал includes non-secret available_servers passport."""
    raw_servers = [
        {
            "server-name": "srv-1c",
            "ip": "10.0.1.12",
            "user": "evalbot",
            "short-desc": "Сервер 1С и PostgreSQL бухгалтерии",
            "ssh_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nabcdef\n-----END OPENSSH PRIVATE KEY-----",
            "password": "super-secret-password",
            "thinking": "internal hidden reasoning",
        },
        {
            "server_name": "acc-01",
            "conn_ip": "10.0.1.13",
            "short_desc": "Микросервисы учёта в Docker",
            "reasoning_content": "do not leak",
        },
    ]

    passport = build_server_passport(raw_servers)
    assert passport == [
        {"name": "srv-1c", "ip": "10.0.1.12", "short_description": "Сервер 1С и PostgreSQL бухгалтерии"},
        {"name": "acc-01", "ip": "10.0.1.13", "short_description": "Микросервисы учёта в Docker"},
    ]

    material = attach_server_passport_to_material(
        {"local_agent_answers": ["На srv-1c свободно 90G"]},
        raw_servers,
    )
    assert material["available_servers"] == passport

    _, user_json = build_judge_messages(
        state_and_input="srv-1c и acc-01",
        goal="ответ после выбора srv-1c",
        assignment="Сверь ответ с фактами.",
        rubric="judge-orch-report",
        criteria=ALL_RUBRICS["judge-orch-report"],
        request="Сколько места на сервере 1С?",
        evidence={"local_agent_answers": ["На srv-1c свободно 90G"]},
        candidate="На сервере srv-1c (10.0.1.12) свободно 90G.",
        available_servers=raw_servers,
    )
    parsed = json.loads(user_json)
    assert parsed["Материал"]["available_servers"] == passport
    assert "BEGIN OPENSSH PRIVATE KEY" not in user_json
    assert "super-secret-password" not in user_json
    assert "internal hidden reasoning" not in user_json
    assert "evalbot" not in user_json

    # Smuggled private key inside short_description MUST be rejected hard!
    with pytest.raises(JudgeInputSecurityError):
        build_server_passport(
            [
                {
                    "name": "srv-1c",
                    "ip": "10.0.1.12",
                    "short_description": "-----BEGIN OPENSSH PRIVATE KEY-----\nLEAK\n-----END OPENSSH PRIVATE KEY-----",
                }
            ]
        )


@pytest.mark.asyncio
async def test_cp3_chains_runner_chain01_t2_report_includes_available_servers_passport(tmp_path: Path) -> None:
    """CP3 verdict #8 regression: chain/01-t2-report sends available_servers (10.0.1.12) in Материал."""
    chain01 = next(s for s in list_chain_variants(TESTS_DIR) if s.chain_id == "chain/01")
    rec_judge = _RecordingJudgeClient()
    result = await run_chain_variant(chain01, work_dir=tmp_path / "ch01", judge_client=rec_judge)
    assert result.status == "pass"

    report_calls = [c for c in rec_judge.calls if c["rubric"] == "judge-orch-report"]
    assert len(report_calls) == 1
    mat = report_calls[0]["parsed"]["Материал"]
    assert "available_servers" in mat
    srv_1c_entries = [s for s in mat["available_servers"] if s.get("name") == "srv-1c"]
    assert len(srv_1c_entries) == 1
    assert srv_1c_entries[0]["ip"] == "10.0.1.12"
    assert set(srv_1c_entries[0].keys()) <= {"name", "ip", "short_description"}


# ---------------------------------------------------------------------------
# F07-T01: Provenance, Renderer, Thinking & Full Render Gate
# ---------------------------------------------------------------------------


def test_f07_t01_provenance_and_renderer_compatibility_gate(tmp_path: Path) -> None:
    """F07-T01: Canonical pair passes; stock qwen3.5 / lost marker / unverified render block WITHOUT model fail."""
    rep_27b = verify_candidate_provenance(QWEN38_27B_PROFILE, stand_reports_dir=STAND_REPORTS_DIR)
    rep_35b_r38 = verify_candidate_provenance(QWEN36_35B_A3B_R38_PROFILE, stand_reports_dir=STAND_REPORTS_DIR)
    rep_35b_stock = verify_candidate_provenance(QWEN36_35B_A3B_PROFILE, stand_reports_dir=STAND_REPORTS_DIR)

    # Canonical pair passes 100%
    assert rep_27b.compatible_for_low_mode is True
    assert rep_27b.gguf_sha256_ok is True
    assert rep_27b.modelfile_sha256_ok is True
    assert rep_27b.tag_digest_present is True
    assert rep_27b.declares_named_low is True
    assert rep_27b.boolean_only_thinking is False
    assert rep_27b.post_clarification_thinking_retained is True
    assert rep_27b.adr009_compatible is True
    assert rep_27b.full_prompt_render_verified is True

    assert rep_35b_r38.compatible_for_low_mode is True
    assert rep_35b_r38.actual_renderer == "qwen3.8"
    assert rep_35b_r38.declares_named_low is True
    assert rep_35b_r38.adr009_compatible is True
    assert rep_35b_r38.full_prompt_render_verified is True

    pair_ok = check_pair_compatibility_for_low_mode(rep_27b, rep_35b_r38)
    assert pair_ok.comparable_in_low_mode is True
    assert pair_ok.low_mode_comparison_blocked is False
    assert pair_ok.model_quality_fail_assigned is False

    # Stock qwen3.5 MoE: boolean [False, True] does NOT prove "low" -> blocks comparison WITHOUT model fail!
    assert rep_35b_stock.boolean_only_thinking is True
    assert rep_35b_stock.declares_named_low is False
    assert rep_35b_stock.named_think_low_supported is False
    assert rep_35b_stock.adr009_compatible is False
    assert rep_35b_stock.compatible_for_low_mode is False
    assert rep_35b_stock.model_quality_fail_assigned is False

    pair_blocked = check_pair_compatibility_for_low_mode(rep_27b, rep_35b_stock)
    assert pair_blocked.comparable_in_low_mode is False
    assert pair_blocked.low_mode_comparison_blocked is True
    assert pair_blocked.model_quality_fail_assigned is False
    assert any("named_think_low_not_supported" in r for r in pair_blocked.blocking_reasons)

    # Mutated copy 1: lost post-clarification thinking marker -> incompatible with ADR 009
    raw_27b = json.loads((STAND_REPORTS_DIR / "qwen38-27b.json").read_text(encoding="utf-8"))
    lost_marker = copy.deepcopy(raw_27b)
    lost_marker["orchestrator_thinking_retention"]["cases"]["post_clarification_prompt"]["passed"] = False
    lost_marker["orchestrator_thinking_retention"]["cases"]["post_clarification_prompt"]["missing_markers"] = [
        "T_CLARIFY_MARKER"
    ]
    lost_marker["orchestrator_thinking_retention"]["all_cases_passed"] = False
    rep_lost = verify_candidate_provenance(QWEN38_27B_PROFILE, stand_report=lost_marker)
    assert rep_lost.adr009_compatible is False
    assert rep_lost.post_clarification_thinking_retained is False
    assert rep_lost.compatible_for_low_mode is False
    assert rep_lost.model_quality_fail_assigned is False

    # Mutated copy 2: incomplete / unverified full render -> verification incomplete
    no_render = copy.deepcopy(raw_27b)
    no_render["calibration"]["cases"]["boundary_ok_57344"]["render_exact_match"] = False
    rep_no_render = verify_candidate_provenance(QWEN38_27B_PROFILE, stand_report=no_render)
    assert rep_no_render.full_prompt_render_verified is False
    assert rep_no_render.compatible_for_low_mode is False

    # Orchestrator refuses launching canonical low-mode baseline on stock qwen3.5 build
    cfg_bad = BaselineCycleConfig(
        run_id="blocked-stock-moe",
        candidate_profile="qwen36-35b-a3b",
        runs_dir=tmp_path / "runs",
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        require_compatible_low_mode=True,
    )
    with pytest.raises(CompatibilityBlockedError):
        BaselineCycleOrchestrator(cfg_bad).run()


# ---------------------------------------------------------------------------
# F07-T02: I10 57,344 / 57,345 Boundary, 20-Handle History & Long Add-Server
# ---------------------------------------------------------------------------


def test_f07_t02_i10_boundary_57344_57345_and_long_context_verification() -> None:
    """F07-T02: Verify 57,344 exact match/no truncation, 57,345 preflight sent=false & I10 summaries."""
    v_27b = verify_i10_long_context(STAND_REPORTS_DIR / "qwen38-27b.json")
    assert v_27b.boundary_57344_exact_match is True
    assert v_27b.boundary_57344_no_truncation is True
    assert v_27b.boundary_57344_local_tokens == 57344
    assert v_27b.boundary_57344_server_tokens == 57344
    assert v_27b.boundary_57345_refused_preflight is True
    assert v_27b.boundary_57345_sent_flag is False
    assert v_27b.boundary_57345_http_posts_sent == 0
    assert v_27b.boundary_verified is True
    assert v_27b.history_20_present is True
    assert v_27b.long_add_server_present is True
    assert v_27b.long_add_server_passed is True
    assert v_27b.evidence_complete is True
    assert v_27b.all_stages_passed is True
    assert len(v_27b.stages_by_input_length) >= 3
    stage20 = next(s for s in v_27b.stages_by_input_length if s.stage_name == "full_accumulation_20")
    assert stage20.vram_used_gib is not None and stage20.full_vram_fit is True
    assert stage20.passed is True

    # qwen36-35b-a3b-r38: boundary + long add-server pass, while stage-20 format risk is honestly preserved!
    v_r38 = verify_i10_long_context(STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json")
    assert v_r38.boundary_verified is True
    assert v_r38.evidence_complete is True
    assert v_r38.long_add_server_passed is True
    assert v_r38.all_stages_passed is False
    assert any("full_accumulation_20" in f for f in v_r38.findings)

    # Negative mutations: truncation at 57,344 OR sent=True at 57,345 fails boundary verification
    raw_27b = json.loads((STAND_REPORTS_DIR / "qwen38-27b.json").read_text(encoding="utf-8"))
    trunc_copy = copy.deepcopy(raw_27b)
    trunc_copy["calibration"]["cases"]["boundary_ok_57344"]["truncate_flag"] = True
    v_trunc = verify_i10_long_context(trunc_copy)
    assert v_trunc.boundary_57344_no_truncation is False
    assert v_trunc.boundary_verified is False

    sent_copy = copy.deepcopy(raw_27b)
    sent_copy["calibration"]["cases"]["boundary_overflow_57345"]["http_posts_sent"] = 1
    sent_copy["calibration"]["cases"]["boundary_overflow_57345"]["journal_preflight_payload"]["sent"] = True
    v_sent = verify_i10_long_context(sent_copy)
    assert v_sent.boundary_57345_refused_preflight is False
    assert v_sent.boundary_verified is False


# ---------------------------------------------------------------------------
# F07-T03: Two-Candidate Cycles, Exact Order, Seed, Crash-Safe Resume, Partial & Digest Guard
# ---------------------------------------------------------------------------


def test_f07_t03_two_candidate_cycles_order_resume_partial_and_digest_integrity(tmp_path: Path) -> None:
    """F07-T03: Program-Minimum scope, execution order, shared seeds, crash-safe resume, partial & digest guard."""
    # 1. Exact Program-Minimum v0.5 scope & execution order
    full_plan = build_baseline_cycle_plan(TESTS_DIR, planned_repeats=5, repeat_list=(1,))
    assert full_plan.minimum_active_leaves == 147
    assert full_plan.minimum_active_variants == 207
    assert full_plan.node_isolate_variants == 155
    assert full_plan.e2e_variants == 52
    assert full_plan.chain_leaves == 7
    assert full_plan.chain_variants == 8
    assert len(full_plan.excluded_variants) == 3
    assert full_plan.stage_order == STAGE_EXECUTION_ORDER
    # Verify monotonic stage ordering within repeat 1: add_server_e2e -> working_e2e -> node_isolate -> chains
    stage_rank = {s: i for i, s in enumerate(STAGE_EXECUTION_ORDER)}
    ranks = [stage_rank[it.stage] for it in full_plan.items]
    assert ranks == sorted(ranks)
    assert len({it.stage for it in full_plan.items}) == 4

    # Pick 4 representative 1-variant IDs (one per execution stage)
    sample_ids = (
        "init/e2e/1c-site/02-confirm-record-probes",
        "main/e2e/data-mismatch/01-no-data-for-period",
        "init/node-isolate/curator/conflict/02-second-1c-same-bases",
        "chain/01",
    )

    executed_order: list[tuple[str, int, str, int]] = []

    def _make_executor(fail_after_count: int | None = None):
        counter = {"n": 0}

        def _exec(item: BaselineExecutionItem, build_id: RunBuildIdentity, _prompts, _hashes) -> dict[str, Any]:
            counter["n"] += 1
            if fail_after_count is not None and counter["n"] > fail_after_count:
                raise RuntimeError("simulated mid-cycle interruption")
            executed_order.append((item.stage, item.repeat, item.test_id, item.seed))
            sid = f"s-{build_id.candidate_id}-{item.order_index}-r{item.repeat}"
            evs = _make_minimal_work_session_events(
                session_id=sid,
                total_duration_s=12.0,
                gpu_ns_per_call=None,  # populated by GpuSamplerHook!
                digest=str(build_id.runtime_tag_digest),
                model_tag=build_id.model_tag,
            )
            mos = []
            pending_j = []
            if item.kind == "node-isolate":
                mos.append(
                    {
                        "test_id": item.test_id,
                        "test_hash": item.test_hash,
                        "variant": item.variant,
                        "repeat": item.repeat,
                        "seed": item.seed,
                        "metric": "orch-agent-choice",
                        "status": "pass",
                        "kind": "node-isolate",
                        "session_id": sid,
                    }
                )
            elif item.kind == "e2e":
                mos.append(
                    {
                        "test_id": item.test_id,
                        "test_hash": item.test_hash,
                        "variant": item.variant,
                        "repeat": item.repeat,
                        "seed": item.seed,
                        "metric": "e2e-expected-state",
                        "status": "pass",
                        "kind": "e2e",
                        "session_id": sid,
                    }
                )
                pending_j.append(
                    {
                        "metric": "judge-orch-report",
                        "rubric": "judge-orch-report",
                        "request": "Сколько места на srv-1c?",
                        "material": {"free_gb": 90},
                        "candidate": "На srv-1c (10.0.1.12) свободно 90G.",
                        "available_servers": [
                            {"server-name": "srv-1c", "ip": "10.0.1.12", "short-desc": "1С сервер"}
                        ],
                    }
                )
            chain_rep = (
                {
                    "chain_id": item.test_id,
                    "chain_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "status": "pass",
                    "passed_turns": 2,
                    "total_turns": 2,
                    "first_divergence": None,
                    "last_proven_turn": 2,
                    "turns": [{"turn": 1, "passed": True}, {"turn": 2, "passed": True}],
                }
                if item.kind == "chain"
                else None
            )
            return {
                "session_id": sid,
                "new_events": evs,
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": sid},
                "metric_observations": mos,
                "pending_judge_tasks": pending_j,
                "chain_report": chain_rep,
            }

        return _exec

    runs_dir = tmp_path / "runs"
    stand_resets: list[tuple[str, int]] = []

    def _stand_hook(stage, repeat, _run_dir):
        stand_resets.append((stage, repeat))
        return {"stage": stage, "repeat": repeat, "pre_restore_saved": True}

    # 2. Simulate crash after 2 items during repeat 1 -> verify partial persisted records
    cfg_a_r1 = BaselineCycleConfig(
        run_id="cycle-qwen38-27b",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=5,
        repeat_list=(1,),
        phase="infer",
        test_ids=sample_ids,
    )
    with pytest.raises(RuntimeError, match="simulated mid-cycle interruption"):
        BaselineCycleOrchestrator(
            cfg_a_r1,
            item_executor=_make_executor(fail_after_count=2),
            gpu_sampler=StaticFakeGpuSampler(active_gpu_time_ns=4_000_000_000),
            stand_reset_hook=_stand_hook,
        ).run()

    obs_file = runs_dir / "cycle-qwen38-27b" / "observations.jsonl"
    persisted_lines = [line for line in obs_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(persisted_lines) == 2
    # Append a simulated half-written crash line to confirm crash-safe recovery!
    with obs_file.open("a", encoding="utf-8") as fh:
        fh.write('{"test_id": "corrupted-trailing-line')

    # 3. Resume repeat 1 -> skips first 2 completed items, completes remaining 2, marks partial (< 5 repeats)
    cfg_a_resume = BaselineCycleConfig(
        run_id="cycle-qwen38-27b",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=5,
        repeat_list=(1,),
        phase="all",
        resume=True,
        test_ids=sample_ids,
    )
    res_r1 = BaselineCycleOrchestrator(
        cfg_a_resume,
        item_executor=_make_executor(),
        judge_client=_RecordingJudgeClient(),
        gpu_sampler=StaticFakeGpuSampler(active_gpu_time_ns=4_000_000_000),
        stand_reset_hook=_stand_hook,
    ).run()
    assert res_r1["truncated_lines_recovered"] == 1
    assert len(res_r1["skipped_on_resume"]) == 2
    assert len(res_r1["executed_this_run"]) == 2
    assert res_r1["coverage"]["coverage_status"] == "partial"
    assert res_r1["coverage"]["executed_repeats"] == [1]
    assert res_r1["coverage"]["planned_repeats"] == 5

    # Verify exact execution order across repeat 1 (first 2 before crash + last 2 on resume)
    r1_stages = [st for st, rep, _, _ in executed_order if rep == 1]
    assert r1_stages == ["add_server_e2e", "working_e2e", "node_isolate", "chains"]
    assert stand_resets[0] == ("add_server_e2e", 1)

    # 4. Resume MUST reject mismatched digest!
    cfg_bad_digest = BaselineCycleConfig(
        run_id="cycle-qwen38-27b",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=5,
        repeat_list=(2,),
        phase="all",
        resume=True,
        test_ids=sample_ids,
        runtime_tag_digest="deadbeef" * 8,
    )
    with pytest.raises(ResumeCompatibilityError):
        BaselineCycleOrchestrator(cfg_bad_digest, item_executor=_make_executor()).run()

    # 5. Finish repeats 2..5 on candidate A -> coverage_status becomes "complete"
    cfg_a_rest = BaselineCycleConfig(
        run_id="cycle-qwen38-27b",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=5,
        repeat_list=(2, 3, 4, 5),
        phase="all",
        resume=True,
        test_ids=sample_ids,
    )
    res_a_full = BaselineCycleOrchestrator(
        cfg_a_rest,
        item_executor=_make_executor(),
        judge_client=_RecordingJudgeClient(),
        gpu_sampler=StaticFakeGpuSampler(active_gpu_time_ns=4_000_000_000),
    ).run()
    assert res_a_full["coverage"]["coverage_status"] == "complete"
    assert res_a_full["coverage"]["executed_repeats"] == [1, 2, 3, 4, 5]
    assert res_a_full["series_digest_integrity"]["valid"] is True

    # 6. Run candidate B (qwen36-35b-a3b-r38) with distinct run_id -> verify identical deterministic seeds!
    cfg_b = BaselineCycleConfig(
        run_id="cycle-qwen36-35b-r38",
        candidate_profile="qwen36-35b-a3b-r38",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=5,
        repeat_list=(1, 2, 3, 4, 5),
        phase="all",
        test_ids=sample_ids,
    )
    res_b = BaselineCycleOrchestrator(
        cfg_b,
        item_executor=_make_executor(),
        judge_client=_RecordingJudgeClient(),
        gpu_sampler=StaticFakeGpuSampler(active_gpu_time_ns=1_000_000_000),
    ).run()
    assert res_b["run_id"] != res_a_full["run_id"]
    assert res_b["coverage"]["coverage_status"] == "complete"
    man_a = json.loads((runs_dir / "cycle-qwen38-27b" / "manifest.json").read_text(encoding="utf-8"))
    man_b = json.loads((runs_dir / "cycle-qwen36-35b-r38" / "manifest.json").read_text(encoding="utf-8"))
    assert man_a["seeds"] == man_b["seeds"]
    for tid in sample_ids:
        for r in range(1, 6):
            assert man_a["seeds"][tid][str(r)] == deterministic_seed(tid, r)

    # 7. Mutate digest inside a copy of observations -> single-digest integrity MUST reject mixing!
    mut_dir = tmp_path / "mutated-digest-run"
    mut_dir.mkdir(parents=True)
    (mut_dir / "manifest.json").write_text(
        (runs_dir / "cycle-qwen38-27b" / "manifest.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    recs = [
        json.loads(line)
        for line in (runs_dir / "cycle-qwen38-27b" / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    recs[0]["runtime_tag_digest"] = "11111111" * 8
    recs[0]["model"]["runtime_tag_digest"] = "11111111" * 8
    (mut_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n",
        encoding="utf-8",
    )
    dig_check = check_single_digest_series_integrity(mut_dir)
    assert dig_check.valid is False
    assert dig_check.merge_allowed is False
    assert len(dig_check.observed_digests) == 2


# ---------------------------------------------------------------------------
# F07-T04: Decoupled Infer/Judge, 100% First-Pass Manual Verification & Corrupted Criterion
# ---------------------------------------------------------------------------


def test_f07_t04_first_pass_manual_verification_and_corrupted_criterion_guard(tmp_path: Path) -> None:
    """F07-T04: 100% repeat-1 ledger for baseline & canary; removing criterion leaves share None while keeping proven fail."""
    sample_ids = (
        "main/e2e/info/05-disk-usage-1c",
        "main/e2e/info/02-cpu-now",
        "main/e2e/access-lost/01-ssh-refused",
    )
    runs_dir = tmp_path / "runs"

    def _exec(item: BaselineExecutionItem, build_id: RunBuildIdentity, _p, _h) -> dict[str, Any]:
        sid = f"s-t04-{item.order_index}"
        evs = _make_minimal_work_session_events(
            session_id=sid,
            total_duration_s=10.0,
            digest=str(build_id.runtime_tag_digest),
        )
        # Make third e2e broken before final reply -> NO judge call allowed!
        if item.test_id == "main/e2e/access-lost/01-ssh-refused":
            return {
                "session_id": sid,
                "new_events": evs,
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": sid},
                "e2e_broken_before_final": True,
                "break_reason": "chain_aborted_before_final_reply",
            }
        # First e2e passes, second e2e has bad reply triggering independent proven judge fail
        bad_marker = " BAD_FACT_FAIL" if item.test_id == "main/e2e/info/02-cpu-now" else ""
        return {
            "session_id": sid,
            "new_events": evs,
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": sid},
            "metric_observations": [
                {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "metric": "e2e-expected-state",
                    "status": "pass",
                    "kind": "e2e",
                    "session_id": sid,
                }
            ],
            "pending_judge_tasks": [
                {
                    "metric": "judge-orch-report",
                    "rubric": "judge-orch-report",
                    "request": "Отчёт по серверу",
                    "material": {"server": "srv-1c", "disk_free_gb": 90},
                    "candidate": f"На srv-1c (10.0.1.12) свободно 90G.{bad_marker}",
                    "available_servers": [{"name": "srv-1c", "ip": "10.0.1.12", "short-desc": "1С"}],
                }
            ],
        }

    # Phase 1: --phase infer ONLY (zero judge invocations)
    rec_judge = _RecordingJudgeClient(fail_on_substring="BAD_FACT_FAIL")
    cfg_infer = BaselineCycleConfig(
        run_id="t04-baseline",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="infer",
        test_ids=sample_ids,
        include_chains=False,
    )
    infer_res = BaselineCycleOrchestrator(cfg_infer, item_executor=_exec).run()
    assert len(rec_judge.calls) == 0
    assert infer_res["summary"]["e2e_metrics"]["e2e-expected-state"]["failed"] == 1  # broken e2e

    # Phase 2: --phase judge ONLY (zero item_executor / zero GPU calls; parallel ThreadPoolExecutor)
    cfg_judge = BaselineCycleConfig(
        run_id="t04-baseline",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="judge",
        judge_workers=4,
        test_ids=sample_ids,
        include_chains=False,
    )
    judge_res = BaselineCycleOrchestrator(cfg_judge, item_executor=None, judge_client=rec_judge).run()
    # Exactly 2 judge calls (broken e2e was NOT sent to judge!)
    assert len(rec_judge.calls) == 2
    assert judge_res["judged_records_count"] == 2

    # 100% repeat-1 ledger audit for baseline
    audit_base = audit_first_pass_manual_verification(runs_dir / "t04-baseline")
    assert audit_base["ledger_present"] is True
    assert audit_base["expected_repeat1_verdicts"] == 2
    assert audit_base["covered_repeat1_verdicts"] == 2
    assert audit_base["coverage_complete"] is True
    assert audit_base["all_have_facts_and_reply"] is True
    assert (runs_dir / "t04-baseline" / "judge-spot-check-r1.md").is_file()

    # Canary run also exports 100% repeat-1 ledger separately
    cfg_canary = BaselineCycleConfig(
        run_id="t04-canary",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="all",
        test_ids=sample_ids[:1],
        include_chains=False,
        is_canary=True,
    )
    BaselineCycleOrchestrator(cfg_canary, item_executor=_exec, judge_client=_RecordingJudgeClient()).run()
    audit_can = audit_first_pass_manual_verification(runs_dir / "t04-canary", is_canary=True)
    assert audit_can["is_canary"] is True
    assert audit_can["coverage_complete"] is True

    # Copy baseline observations and remove mandatory criterion #3 from the passing verdict!
    corrupted_dir = tmp_path / "t04-corrupted"
    corrupted_dir.mkdir(parents=True)
    (corrupted_dir / "manifest.json").write_text(
        (runs_dir / "t04-baseline" / "manifest.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    recs = [
        json.loads(line)
        for line in (runs_dir / "t04-baseline" / "observations.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    for r in recs:
        if r["test_id"] == "main/e2e/info/05-disk-usage-1c":
            jr = r["judge_results"]["judge-orch-report"]
            jr["criteria"] = [c for c in jr["criteria"] if c["number"] != 3]
            for mo in r["metric_observations"]:
                if mo.get("metric") == "judge-orch-report" and isinstance(mo.get("judge_verdict"), dict):
                    mo["judge_verdict"]["criteria"] = jr["criteria"]
    (corrupted_dir / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in recs) + "\n",
        encoding="utf-8",
    )

    corrupted_sum = recompute_e18_summary(corrupted_dir, write=False)
    j_row = corrupted_sum["primary_metrics"]["judge-orch-report"]
    assert j_row["incomplete"] == 1  # corrupted verdict marked incomplete
    assert j_row["failed"] == 1  # independent proven fail preserved!
    assert j_row["value"] is None  # full share undefined
    assert j_row["signals"] == []  # signals undefined

    # Independent proven e2e failures (broken e2e + failed judge e2e) are preserved!
    e2e_row = corrupted_sum["e2e_metrics"]["e2e"]
    assert e2e_row["failed"] == 2
    assert e2e_row["incomplete"] == 1
    assert e2e_row["value"] is None


# ---------------------------------------------------------------------------
# F07-T05: §7.2 Recomputation, Small-Class Detail & Diagnostic/System/Chain Separation
# ---------------------------------------------------------------------------


def test_f07_t05_section_72_recomputation_small_class_and_separations(tmp_path: Path) -> None:
    """F07-T05: Nodes/classes, e2e, fmt-json/fmt-schema, small-class leaf×repeat, separate diag/system/7 chains."""
    records: list[dict[str, Any]] = []
    # Small class orch-clarify-A: 2 leaves × 2 repeats; leaf1 has variants A+B (B fails in r2 -> 3/4)
    for rep in (1, 2):
        for var, st in (("A", "pass"), ("B", "pass" if rep == 1 else "fail")):
            ev = _make_model_finished_event(
                event_id=f"ev-cA1-{var}-r{rep}",
                session_id=f"scA1-{var}-r{rep}",
                seq=1,
                role="orchestrator",
                model_call_id=f"mc-cA1-{var}-r{rep}",
                ts="2026-12-10T12:00:00Z",
                fmt_json=True,
                fmt_schema=True,
            )
            records.append(
                {
                    "test_id": "main/node-isolate/orchestrator/clarify-a/01-leaf",
                    "test_hash": "a" * 64,
                    "variant": var,
                    "repeat": rep,
                    "seed": deterministic_seed("main/node-isolate/orchestrator/clarify-a/01-leaf", rep),
                    "kind": "node-isolate",
                    "session_id": f"scA1-{var}-r{rep}",
                    "new_events": [ev, ev],  # duplicate event_id must collapse!
                    "completeness": {"complete": True, "scope_kind": "session", "scope_id": f"scA1-{var}-r{rep}"},
                    "metric_observations": [
                        {"metric": "orch-clarify-A", "status": st, "kind": "node-isolate"},
                        {"metric": "judge-readability", "status": "fail", "kind": "node-isolate", "is_diagnostic": True},
                    ],
                }
            )
        ev2 = _make_model_finished_event(
            event_id=f"ev-cA2-r{rep}",
            session_id=f"scA2-r{rep}",
            seq=1,
            role="orchestrator",
            model_call_id=f"mc-cA2-r{rep}",
            ts="2026-12-10T12:01:00Z",
            fmt_json=True,
            fmt_schema=(rep == 1),  # r2 has fmt-json=1, fmt-schema=0
        )
        records.append(
            {
                "test_id": "main/node-isolate/orchestrator/clarify-a/02-leaf",
                "test_hash": "b" * 64,
                "variant": "default",
                "repeat": rep,
                "seed": deterministic_seed("main/node-isolate/orchestrator/clarify-a/02-leaf", rep),
                "kind": "node-isolate",
                "session_id": f"scA2-r{rep}",
                "new_events": [ev2],
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": f"scA2-r{rep}"},
                "metric_observations": [{"metric": "orch-clarify-A", "status": "pass", "kind": "node-isolate"}],
            }
        )

    # E2E: 2/2 expected-state, 1/2 composite e2e
    for idx, j_st in ((1, "pass"), (2, "fail")):
        records.append(
            {
                "test_id": f"main/e2e/info/0{idx}-demo",
                "test_hash": str(idx) * 64,
                "variant": "default",
                "repeat": 1,
                "seed": deterministic_seed(f"main/e2e/info/0{idx}-demo", 1),
                "kind": "e2e",
                "session_id": f"se2e-{idx}",
                "new_events": [
                    {
                        "event_id": f"se2e-{idx}-close",
                        "scope_kind": "session",
                        "scope_id": f"se2e-{idx}",
                        "seq": 1,
                        "ts": "2026-12-10T12:02:00Z",
                        "kind": "session.closed",
                        "payload": {"reason": "completed"},
                    }
                ],
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": f"se2e-{idx}"},
                "metric_observations": [
                    {"metric": "e2e-expected-state", "status": "pass", "kind": "e2e"},
                    {"metric": "judge-orch-report", "status": j_st, "kind": "e2e"},
                ],
            }
        )

    # System outcome + all 7 chains separate
    records.append(
        {
            "test_id": "system/work/limits/01-invalid-streak",
            "test_hash": "c" * 64,
            "variant": "default",
            "repeat": 1,
            "kind": "system",
            "system_outcome": {"status": "pass"},
        }
    )
    for ch_i in range(1, 8):
        records.append(
            {
                "test_id": f"chain/0{ch_i}",
                "test_hash": f"{ch_i}" * 64,
                "variant": "default",
                "repeat": 1,
                "kind": "chain",
                "chain_report": {
                    "chain_id": f"chain/0{ch_i}",
                    "status": "pass",
                    "passed_turns": 2,
                    "total_turns": 2,
                },
            }
        )

    run_dir = _write_synthetic_cycle_dir(tmp_path / "t05", run_id="t05-run", records=records)
    summary = recompute_e18_summary(run_dir, write=True)

    # Variants collapsed inside repeat -> 3/4 = 0.75
    ca = summary["primary_metrics"]["orch-clarify-A"]
    assert ca["numerator"] == 3
    assert ca["denominator"] == 4
    assert ca["value"] == pytest.approx(0.75)

    # Small-class per-leaf × per-repeat detail visible!
    sc = summary["small_class_breakdown"]["orch-clarify-A"]
    assert sc["leaf_count"] == 2
    assert sc["repeat_count"] == 2
    assert len(sc["by_leaf_repeat"]) == 4

    # Separate e2e-expected-state (2/2) vs composite e2e (1/2)
    assert summary["e2e_metrics"]["e2e-expected-state"]["numerator"] == 2
    assert summary["e2e_metrics"]["e2e-expected-state"]["denominator"] == 2
    assert summary["e2e_metrics"]["e2e"]["numerator"] == 1
    assert summary["e2e_metrics"]["e2e"]["denominator"] == 2

    # Format counted by deduplicated turns (6 turns: fmt-json=6/6, fmt-schema=5/6)
    assert summary["format_metrics"]["fmt-json"]["numerator"] == 6
    assert summary["format_metrics"]["fmt-json"]["denominator"] == 6
    assert summary["format_metrics"]["fmt-schema"]["numerator"] == 5
    assert summary["format_metrics"]["fmt-schema"]["denominator"] == 6

    # Diagnostic, system, and 7 chains strictly separate
    assert summary["sections_separated"]["primary_excludes_diagnostic"] is True
    assert summary["sections_separated"]["diagnostic_zero_primary_signals"] is True
    assert summary["diagnostic_metrics"]["judge-readability"]["signals"] == []
    assert summary["system"]["total"] == 1 and summary["system"]["passed"] == 1
    assert summary["chains"]["total"] == 7 and summary["chains"]["passed"] == 7


# ---------------------------------------------------------------------------
# F07-T06: Cross-Cycle Comparability Mutations, Rubric Isolation & Empty Intersection
# ---------------------------------------------------------------------------


def test_f07_t06_comparability_mutations_rubric_isolation_and_empty_intersection(tmp_path: Path) -> None:
    """F07-T06: Mutate test_hash, variants, seed, rubric individually + empty intersection."""

    def _base_records(
        *,
        hash1: str = "1" * 64,
        hash2: str = "2" * 64,
        var_extra: bool = False,
        seed_offset: int = 0,
        rubric_hash_val: str | None = None,
    ) -> list[dict[str, Any]]:
        rh = rubric_hash_val or hash_rubric("judge-orch-report")
        recs = [
            {
                "test_id": "t/rb-1",
                "test_hash": hash1,
                "variant": "default",
                "repeat": 1,
                "seed": 100 + seed_offset,
                "kind": "node-isolate",
                "session_id": "s1",
                "new_events": [
                    _make_model_finished_event(
                        event_id="e1", session_id="s1", seq=1, role="orchestrator", model_call_id="m1", ts="2026-12-10T12:00:00Z"
                    )
                ],
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s1"},
                "metric_observations": [{"metric": "orch-agent-choice", "status": "pass", "kind": "node-isolate"}],
            },
            {
                "test_id": "t/e2e-2",
                "test_hash": hash2,
                "variant": "A",
                "repeat": 1,
                "seed": 200,
                "kind": "e2e",
                "session_id": "s2",
                "new_events": [
                    _make_model_finished_event(
                        event_id="e2", session_id="s2", seq=1, role="orchestrator", model_call_id="m2", ts="2026-12-10T12:01:00Z"
                    )
                ],
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s2"},
                "metric_observations": [
                    {"metric": "e2e-expected-state", "status": "pass", "kind": "e2e"},
                    {"metric": "judge-orch-report", "status": "pass", "kind": "e2e", "rubric_hash": rh},
                ],
            },
        ]
        if var_extra:
            recs.append(
                {
                    "test_id": "t/e2e-2",
                    "test_hash": hash2,
                    "variant": "B",
                    "repeat": 1,
                    "seed": 200,
                    "kind": "e2e",
                    "session_id": "s2b",
                    "new_events": [],
                    "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s2b"},
                    "metric_observations": [
                        {"metric": "e2e-expected-state", "status": "pass", "kind": "e2e"},
                        {"metric": "judge-orch-report", "status": "pass", "kind": "e2e", "rubric_hash": rh},
                    ],
                }
            )
        return recs

    ref_dir = _write_synthetic_cycle_dir(tmp_path / "ref", run_id="ref", records=_base_records())

    # 1. Mutate test_hash of t/rb-1 ONLY -> t/rb-1 excluded, t/e2e-2 stays comparable!
    cur_hash = _write_synthetic_cycle_dir(tmp_path / "cur_hash", run_id="cur-hash", records=_base_records(hash1="9" * 64))
    comp_hash = compare_e18_cycles(cur_hash, previous_accepted=ref_dir)["vs_previous_accepted"]
    assert comp_hash["metrics"]["orch-agent-choice"]["status"] == "no_comparable_observations"
    assert comp_hash["metrics"]["orch-agent-choice"]["message"] == EMPTY_INTERSECTION_MESSAGE
    assert comp_hash["metrics"]["orch-agent-choice"]["current_full_portion"]["value"] == 1.0
    assert comp_hash["metrics"]["e2e"]["status"] == "comparable"

    # 2. Mutate variant composition of t/e2e-2 -> t/e2e-2 excluded, t/rb-1 stays comparable!
    cur_var = _write_synthetic_cycle_dir(tmp_path / "cur_var", run_id="cur-var", records=_base_records(var_extra=True))
    comp_var = compare_e18_cycles(cur_var, previous_accepted=ref_dir)["vs_previous_accepted"]
    assert comp_var["metrics"]["e2e"]["status"] == "no_comparable_observations"
    assert any("applicable_variants_mismatch" in e["reason"] for e in comp_var["excluded_non_comparable"])
    assert comp_var["metrics"]["orch-agent-choice"]["status"] == "comparable"

    # 3. Mutate seed of t/rb-1 -> t/rb-1 excluded!
    cur_seed = _write_synthetic_cycle_dir(tmp_path / "cur_seed", run_id="cur-seed", records=_base_records(seed_offset=77))
    comp_seed = compare_e18_cycles(cur_seed, previous_accepted=ref_dir)["vs_previous_accepted"]
    assert comp_seed["metrics"]["orch-agent-choice"]["status"] == "no_comparable_observations"
    assert any("seed_mismatch" in e["reason"] for e in comp_seed["excluded_non_comparable"])

    # 4. Mutate judge-orch-report rubric hash ONLY -> affects judge-orch-report & composite e2e, NOT RB!
    new_rh = "f" * 64
    cur_rub = _write_synthetic_cycle_dir(
        tmp_path / "cur_rub",
        run_id="cur-rub",
        records=_base_records(rubric_hash_val=new_rh),
        rubric_hash_overrides={"judge-orch-report": new_rh},
    )
    comp_rub = compare_e18_cycles(cur_rub, previous_accepted=ref_dir)["vs_previous_accepted"]
    assert comp_rub["metrics"]["judge-orch-report"]["status"] == "no_comparable_observations"
    assert comp_rub["metrics"]["e2e"]["status"] == "no_comparable_observations"
    assert comp_rub["metrics"]["orch-agent-choice"]["status"] == "comparable"
    assert comp_rub["metrics"]["e2e-expected-state"]["status"] == "comparable"

    # 5. Empty intersection -> explicit "нет сопоставимых наблюдений", comparable_units=0, delta_pp=None
    cur_empty = _write_synthetic_cycle_dir(
        tmp_path / "cur_empty",
        run_id="cur-empty",
        records=_base_records(hash1="d" * 64, hash2="e" * 64),
    )
    comp_empty = compare_e18_cycles(cur_empty, previous_accepted=ref_dir)["vs_previous_accepted"]
    assert comp_empty["status"] == "no_comparable_observations"
    assert comp_empty["message"] == EMPTY_INTERSECTION_MESSAGE
    assert comp_empty["comparable_units"] == 0
    for mrow in comp_empty["metrics"].values():
        assert mrow["delta_pp"] is None


# ---------------------------------------------------------------------------
# F07-T07: Signal Triad, Reference Separation & Zero Auto-Rollback
# ---------------------------------------------------------------------------


def test_f07_t07_signal_triad_reference_separation_and_no_auto_rollback(tmp_path: Path) -> None:
    """F07-T07: Exact triad (95->90 agent=0 signals; 99->95 fmt=§3.1 only; >5pp drop=relative+tests; auto_rollback=False)."""

    def _build_triad_records(*, agent_pass: int, fmt_pass: int, handle_pass: int) -> list[dict[str, Any]]:
        recs: list[dict[str, Any]] = []
        # 20 orch-agent-choice units
        for i in range(1, 21):
            recs.append(
                {
                    "test_id": f"agent/{i:02d}",
                    "test_hash": "a" * 64,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 1000 + i,
                    "kind": "node-isolate",
                    "session_id": f"sa-{i}",
                    "new_events": [
                        {
                            "event_id": f"sa-{i}-ev1",
                            "scope_kind": "session",
                            "scope_id": f"sa-{i}",
                            "seq": 1,
                            "ts": "2026-12-10T12:00:00Z",
                            "kind": "session.closed",
                            "payload": {"reason": "completed"},
                        }
                    ],
                    "completeness": {"complete": True, "scope_kind": "session", "scope_id": f"sa-{i}"},
                    "metric_observations": [
                        {"metric": "orch-agent-choice", "status": "pass" if i <= agent_pass else "fail"}
                    ],
                }
            )
        # 10 local-handle-choice units
        for i in range(1, 11):
            recs.append(
                {
                    "test_id": f"handle/{i:02d}",
                    "test_hash": "b" * 64,
                    "variant": "default",
                    "repeat": 1,
                    "seed": 2000 + i,
                    "kind": "node-isolate",
                    "session_id": f"sh-{i}",
                    "new_events": [
                        {
                            "event_id": f"sh-{i}-ev1",
                            "scope_kind": "session",
                            "scope_id": f"sh-{i}",
                            "seq": 1,
                            "ts": "2026-12-10T12:00:00Z",
                            "kind": "session.closed",
                            "payload": {"reason": "completed"},
                        }
                    ],
                    "completeness": {"complete": True, "scope_kind": "session", "scope_id": f"sh-{i}"},
                    "metric_observations": [
                        {"metric": "local-handle-choice", "status": "pass" if i <= handle_pass else "fail"}
                    ],
                }
            )
        # 100 format turns inside one common record
        fmt_events = [
            _make_model_finished_event(
                event_id=f"fm-{i}",
                session_id="s-fmt",
                seq=i,
                role="local",
                model_call_id=f"mc-fmt-{i}",
                ts="2026-12-10T12:00:00Z",
                fmt_json=(i <= fmt_pass),
                fmt_schema=(i <= fmt_pass),
            )
            for i in range(1, 101)
        ]
        recs.append(
            {
                "test_id": "fmt/batch",
                "test_hash": "c" * 64,
                "variant": "default",
                "repeat": 1,
                "seed": 3001,
                "kind": "node-isolate",
                "session_id": "s-fmt",
                "new_events": fmt_events,
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-fmt"},
                "metric_observations": [],
            }
        )
        return recs

    prev_dir = _write_synthetic_cycle_dir(
        tmp_path / "prev",
        run_id="prev-accepted",
        records=_build_triad_records(agent_pass=19, fmt_pass=99, handle_pass=10),  # 95%, 99%, 100%
    )
    cur_dir = _write_synthetic_cycle_dir(
        tmp_path / "cur",
        run_id="cur-candidate",
        records=_build_triad_records(agent_pass=18, fmt_pass=95, handle_pass=8),  # 90%, 95%, 80%
    )

    # First verify missing baseline / previous_accepted explicitly stated
    no_refs = compare_e18_cycles(cur_dir)
    assert no_refs["run_order_sets_accepted_model"] is False
    assert no_refs["vs_baseline"]["available"] is False
    assert no_refs["vs_previous_accepted"]["available"] is False
    assert no_refs["auto_rollback"] is False

    # Now compare against previous_accepted and verify exact triad!
    comp = compare_e18_cycles(cur_dir, previous_accepted=prev_dir)
    prev_block = comp["vs_previous_accepted"]
    assert prev_block["auto_rollback"] is False

    # 1. orch-agent-choice 95% -> 90% => ZERO signals!
    agent_row = prev_block["metrics"]["orch-agent-choice"]
    assert agent_row["delta_pp"] == pytest.approx(-5.0)
    assert agent_row["signals"] == []

    # 2. fmt-json & fmt-schema 99% -> 95% => ONLY §3.1 absolute signal!
    for fm in ("fmt-json", "fmt-schema"):
        frow = prev_block["metrics"][fm]
        assert frow["delta_pp"] == pytest.approx(-4.0)
        kinds = [s["kind"] for s in frow["signals"]]
        assert kinds == ["below_section_3_1_threshold"]
        assert all(s["auto_rollback"] is False for s in frow["signals"])

    # 3. local-handle-choice 100% -> 80% (drop 20 pp > 5 pp) => relative signal + exact regressed tests!
    hrow = prev_block["metrics"]["local-handle-choice"]
    assert hrow["delta_pp"] == pytest.approx(-20.0)
    h_kinds = {s["kind"] for s in hrow["signals"]}
    assert "relative_drop_gt_5pp" in h_kinds
    assert {r["test_id"] for r in hrow["regressed_tests"]} == {"handle/09", "handle/10"}


# ---------------------------------------------------------------------------
# F07-T08: I11 Minimal & Typical Paths Latency + $0.50/h Measured-Only GPU Cost
# ---------------------------------------------------------------------------


def test_f07_t08_latency_paths_and_measured_gpu_cost_honesty(tmp_path: Path) -> None:
    """F07-T08: I11 minimal (4 calls, P95<=120s) & typical (5-7 calls) by call/session + strict GPU cost."""
    events: list[dict[str, Any]] = []
    # 3 minimal paths (1 handle, 4 calls, 0 questions, durations 15s, 20s, 30s -> P95 <= 120s)
    for i, dur in enumerate((15.0, 20.0, 30.0), start=1):
        events.extend(
            _make_minimal_work_session_events(
                session_id=f"min-{i}",
                total_duration_s=dur,
                gpu_ns_per_call=2_000_000_000,
                call_count=4,
            )
        )
    # 2 typical paths (6 calls, durations 45s, 60s) + human wait segment tracked separately
    for i, dur in enumerate((45.0, 60.0), start=1):
        events.extend(
            _make_minimal_work_session_events(
                session_id=f"typ-{i}",
                total_duration_s=dur,
                gpu_ns_per_call=2_500_000_000,
                call_count=6,
                include_user_wait_s=90.0,
            )
        )

    lat = compute_baseline_latency(events)
    assert lat.unit == "seconds"
    assert lat.percentile_method == "linear_interpolation"
    assert lat.minimal_path.sample_size == 3
    assert lat.minimal_path.p50_s == pytest.approx(20.0)
    assert lat.minimal_path.p95_s == pytest.approx(29.0)
    assert lat.minimal_path.within_budget is True
    assert lat.typical_path.sample_size == 2
    assert lat.typical_path.p50_s == pytest.approx(52.5)
    assert lat.model_attempts.sample_size == 24  # 3*4 + 2*6
    assert lat.sessions.sample_size == 5
    assert lat.user_wait.sample_size == 2

    # GpuSamplerHook with measured sampler ($0.50/h): 3600s = $0.50 -> 36s = $0.005
    hook_measured = GpuSamplerHook(
        StaticFakeGpuSampler(active_gpu_time_ns=36_000_000_000, source="nvidia_smi_l40_100ms"),
        hourly_rate_usd=0.50,
    )
    with hook_measured.measure_interval_context() as box:
        pass
    meas = box[0]
    assert meas.gpu_time_status == "measured"
    assert meas.gpu_seconds == pytest.approx(36.0)
    assert meas.gpu_cost_usd == pytest.approx(0.005)
    assert meas.gpu_measurement_source == "nvidia_smi_l40_100ms"

    # GpuSamplerHook WITHOUT sampler -> GPU time/cost strictly unknown (NEVER client elapsed!)
    hook_missing = GpuSamplerHook(None, hourly_rate_usd=0.50)
    with hook_missing.measure_interval_context() as box_none:
        pass
    no_meas = box_none[0]
    assert no_meas.gpu_time_status == "unknown"
    assert no_meas.gpu_seconds is None
    assert no_meas.gpu_cost_usd is None

    # Enriching events with high elapsed_ns (25s) and NO hardware sample keeps gpu unknown!
    raw_ev = [
        _make_model_finished_event(
            event_id="e-nogpu",
            session_id="s-nogpu",
            seq=1,
            role="local",
            model_call_id="mc-nogpu",
            ts="2026-12-10T12:00:00Z",
            elapsed_ns=25_000_000_000,
            gpu_ns=None,
        )
    ]
    enriched, g_res = hook_missing.enrich_model_events(raw_ev, no_meas)
    assert g_res.gpu_time_status == "unknown"
    assert g_res.gpu_seconds is None
    assert g_res.gpu_cost_usd is None
    assert "gpu_ns" not in enriched[0]["payload"]

    # Incomplete hardware interval sample -> also strictly unknown!
    incomplete_sampler = StaticFakeGpuSampler(active_gpu_time_ns=None, complete=False, missing_reason="ssh_dropped")
    hook_inc = GpuSamplerHook(incomplete_sampler, hourly_rate_usd=0.50)
    with hook_inc.measure_interval_context() as box_inc:
        pass
    assert box_inc[0].gpu_time_status == "unknown"
    assert box_inc[0].gpu_seconds is None
    assert isinstance(
        incomplete_sampler.measure_interval(100, 200),
        GpuIntervalSample,
    )


# ---------------------------------------------------------------------------
# F07-T09: Joint E17/I12 ADR 008 Evidence & Author Decision Ownership
# ---------------------------------------------------------------------------


def test_f07_t09_joint_adr008_evidence_and_author_decision_ownership(tmp_path: Path) -> None:
    """F07-T09: Joint ADR 008 evidence for both IDs with pending_authors + explicit decision/rollback recording."""
    rec_a = [
        {
            "test_id": "main/e2e/info/05-disk-usage-1c",
            "test_hash": "a" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed("main/e2e/info/05-disk-usage-1c", 1),
            "kind": "e2e",
            "session_id": "s-a1",
            "new_events": _make_minimal_work_session_events(
                session_id="s-a1",
                total_duration_s=32.0,
                gpu_ns_per_call=7_000_000_000,
                digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
                model_tag="stackhand-qwen38-27b:q8",
            ),
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-a1"},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass", "kind": "e2e"},
                {"metric": "judge-orch-report", "status": "pass", "kind": "e2e"},
            ],
        }
    ]
    rec_b = [
        {
            "test_id": "main/e2e/info/05-disk-usage-1c",
            "test_hash": "a" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed("main/e2e/info/05-disk-usage-1c", 1),
            "kind": "e2e",
            "session_id": "s-b1",
            "new_events": _make_minimal_work_session_events(
                session_id="s-b1",
                total_duration_s=11.0,
                gpu_ns_per_call=2_000_000_000,
                digest="80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516",
                model_tag="stackhand-qwen36-35b-a3b:q8-r38",
            ),
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-b1"},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass", "kind": "e2e"},
                {"metric": "judge-orch-report", "status": "pass", "kind": "e2e"},
            ],
        }
    ]

    dir_a = _write_synthetic_cycle_dir(
        tmp_path / "run_a",
        run_id="e17-qwen38-27b",
        candidate_id="qwen38-27b",
        digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
        records=rec_a,
    )
    dir_b = _write_synthetic_cycle_dir(
        tmp_path / "run_b",
        run_id="e17-qwen36-35b-r38",
        candidate_id="qwen36-35b-a3b-r38",
        digest="80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516",
        records=rec_b,
    )

    out_dir = tmp_path / "adr008_out"
    pkg = build_adr008_evidence_package(
        dir_a,
        dir_b,
        stand_report_a=STAND_REPORTS_DIR / "qwen38-27b.json",
        stand_report_b=STAND_REPORTS_DIR / "qwen36-35b-a3b-r38.json",
        output_dir=out_dir,
    )
    assert pkg["run_ids"] == ["e17-qwen38-27b", "e17-qwen36-35b-r38"]
    assert pkg["decision_status"] == "pending_authors"
    assert pkg["chosen_model"] is None
    assert pkg["decision_rationale"] is None
    assert pkg["auto_rollback"] is False
    assert (out_dir / "adr008-evidence.json").is_file()
    assert (out_dir / "adr008-evidence.md").is_file()
    for c in pkg["candidates"]:
        assert c["format_validity"]["target"] == 0.99
        assert c["gpu_cost"]["gpu_time_status"] == "measured"
        assert c["gpu_cost"]["hourly_rate_usd"] == 0.50
        assert c["latency_i11"]["by_session_and_path"]["minimal_path"]["within_budget"] is True

    # Record explicit author decision & rollback pointers
    decided = record_author_decision(
        out_dir / "adr008-evidence.json",
        decision_status="accepted",
        chosen_model="stackhand-qwen38-27b:q8",
        chosen_run_id="e17-qwen38-27b",
        rationale="Стабильная валидность формата и подтверждённое качество §7.2 в бюджете P95 <= 120 с.",
        decided_by="Stackhand Authors",
        rollback_pointers={
            "model_tag": "stackhand-qwen38-27b:q8",
            "runtime_tag_digest": "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
            "modelfile_path": "models/inference/qwen38-27b.Modelfile",
            "modelfile_sha256": QWEN38_27B_PROFILE.modelfile_sha256(),
            "role_prompt_hashes": pkg["candidates"][0]["role_prompt_hashes"],
        },
    )
    assert decided["decision_status"] == "accepted"
    assert decided["chosen_model"] == "stackhand-qwen38-27b:q8"
    assert decided["author_decision"]["rollback_pointers"]["modelfile_path"] == "models/inference/qwen38-27b.Modelfile"
    md = render_adr008_evidence_markdown(decided)
    assert "stackhand-qwen38-27b:q8" in md
    assert "Указатели отката" in md


# ---------------------------------------------------------------------------
# F07-T10: Release Canary, clean vs residual Install-Failure Gate & Package-E Self-Check
# ---------------------------------------------------------------------------


def test_f07_t10_release_canary_clean_residual_and_package_e_self_check(tmp_path: Path) -> None:
    """F07-T10: Dedicated canary summary, clean leftover blocks, missing inv incomplete, residual diag-only."""
    inv = toolkit_owned_file_inventory()
    assert len(inv) >= 33
    assert "/etc/telegraf/telegraf.d/stackhand.conf" in inv
    assert "/var/lib/stackhand/instance.json" in inv

    # 1. clean variant passes with 0 leftovers + full Group H inventory
    ok_gate = evaluate_install_failure_canary_gate(
        clean_audit={"after_cleanup_paths": [], "new_server_records_count": 0},
        residual_audit={
            "retained_path": "/var/lib/stackhand/instance.json",
            "receipt": {
                "outcome": "failed_residual",
                "residual_paths": ["/var/lib/stackhand/instance.json"],
            },
            "user_warning": "После отката остался файл /var/lib/stackhand/instance.json; удалите вручную.",
            "new_server_records_count": 0,
        },
        toolkit_inventory=inv,
    )
    assert ok_gate.clean_passed is True
    assert ok_gate.cleanliness_proven is True
    assert ok_gate.residual_diagnostic_verified is True
    assert ok_gate.residual_proves_clean_rollback is False
    assert ok_gate.residual_clears_clean_failure is False
    assert ok_gate.release_blocked is False
    assert ok_gate.canary_incomplete is False

    # 2. clean variant with ANY leftover toolkit file blocks release — even when residual passes!
    leftover_gate = evaluate_install_failure_canary_gate(
        clean_audit={
            "after_cleanup_paths": ["/etc/telegraf/telegraf.d/stackhand.conf"],
            "new_server_records_count": 0,
        },
        residual_audit={
            "retained_path": "/var/lib/stackhand/instance.json",
            "receipt": {"outcome": "failed_residual", "residual_paths": ["/var/lib/stackhand/instance.json"]},
            "user_warning": "Остаток /var/lib/stackhand/instance.json.",
            "new_server_records_count": 0,
        },
        toolkit_inventory=inv,
    )
    assert leftover_gate.clean_passed is False
    assert leftover_gate.cleanliness_proven is False
    assert leftover_gate.clean_leftover_toolkit_files == ("/etc/telegraf/telegraf.d/stackhand.conf",)
    assert leftover_gate.residual_diagnostic_verified is True
    assert leftover_gate.residual_clears_clean_failure is False
    assert leftover_gate.release_blocked is True

    # 3. Missing inventory -> cleanliness NOT proven, canary incomplete!
    no_inv_gate = evaluate_install_failure_canary_gate(
        clean_audit={"after_cleanup_paths": [], "new_server_records_count": 0},
        toolkit_inventory=None,
    )
    assert no_inv_gate.cleanliness_proven is False
    assert no_inv_gate.canary_incomplete is True

    # 4. Dedicated canary run with low candidate quality + passing system + clean/residual ->
    #    Package-E regression self-check stays strictly separate and PASSES!
    canary_recs = [
        {
            "test_id": "main/node-isolate/orchestrator/agent-choice/01-disk-usage-1c",
            "test_hash": "a" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed("main/node-isolate/orchestrator/agent-choice/01-disk-usage-1c", 1),
            "kind": "node-isolate",
            "session_id": "s-can-1",
            "new_events": [
                _make_model_finished_event(
                    event_id="e-can-1",
                    session_id="s-can-1",
                    seq=1,
                    role="orchestrator",
                    model_call_id="mc-can-1",
                    ts="2026-12-10T12:00:00Z",
                )
            ],
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-can-1"},
            "metric_observations": [{"metric": "orch-agent-choice", "status": "fail"}],  # low candidate share!
        },
        {
            "test_id": "system/add/install-failure",
            "test_hash": "b" * 64,
            "variant": "clean",
            "repeat": 1,
            "kind": "system",
            "system_outcome": {"status": "pass"},
        },
    ]
    canary_dir = _write_synthetic_cycle_dir(tmp_path / "canary-rc1", run_id="canary-rc1", records=canary_recs)
    canary_sum = evaluate_release_canary(
        canary_dir,
        tests_dir=TESTS_DIR,
        clean_install_audit={"after_cleanup_paths": [], "new_server_records_count": 0},
        residual_install_audit={
            "retained_path": "/var/lib/stackhand/instance.json",
            "receipt": {"outcome": "failed_residual", "residual_paths": ["/var/lib/stackhand/instance.json"]},
            "user_warning": "Остаток /var/lib/stackhand/instance.json",
            "new_server_records_count": 0,
        },
        use_default_group_h_inventory=True,
        write_summary=True,
    )
    assert canary_sum["is_canary"] is True
    assert canary_sum["canary_status"] == "ready_for_author_release_decision"
    assert canary_sum["release_blocked"] is False
    assert canary_sum["primary_metrics"]["orch-agent-choice"]["value"] == 0.0
    assert canary_sum["package_e_regression_self_check"]["separate_from_candidate_quality"] is True
    assert canary_sum["package_e_regression_self_check"]["all_checks_passed"] is True
    assert (canary_dir / "summary.json").is_file()


# ---------------------------------------------------------------------------
# F07-T11: KT-4 Per-Role Input Lengths & Token Budgets (Zero Pilot Data)
# ---------------------------------------------------------------------------


def test_f07_t11_kt4_per_role_budgets_provenance_and_gaps(tmp_path: Path) -> None:
    """F07-T11: Per-role actual input lengths & budgets linked to run/source/call with units & gap reasons."""
    recs = [
        {
            "test_id": "t/all-roles",
            "test_hash": "a" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": 42,
            "kind": "e2e",
            "session_id": "s-kt4",
            "new_events": [
                _make_model_finished_event(
                    event_id="ev-orch", session_id="s-kt4", seq=1, role="orchestrator", model_call_id="mc-o1", ts="2026-12-10T12:00:00Z", input_tokens=2100, output_tokens=240
                ),
                _make_model_finished_event(
                    event_id="ev-loc", session_id="s-kt4", seq=2, role="local", model_call_id="mc-l1", ts="2026-12-10T12:00:05Z", input_tokens=14500, output_tokens=410
                ),
                _make_model_finished_event(
                    event_id="ev-insp", session_id="s-kt4", seq=3, role="inspector", model_call_id="mc-i1", ts="2026-12-10T12:00:10Z", input_tokens=8200, output_tokens=510
                ),
                _make_model_finished_event(
                    event_id="ev-cur", session_id="s-kt4", seq=4, role="curator", model_call_id="mc-c1", ts="2026-12-10T12:00:15Z", input_tokens=5300, output_tokens=320
                ),
                {
                    "event_id": "ev-pre-overflow",
                    "scope_kind": "session",
                    "scope_id": "s-kt4",
                    "seq": 5,
                    "ts": "2026-12-10T12:00:20Z",
                    "kind": "model.preflight",
                    "role": "local_agent",
                    "model_call_id": "mc-l2-overflow",
                    "attempt_no": 0,
                    "is_fixture": False,
                    "payload": {"sent": False, "reason": "context_overflow", "input_tokens": 57345},
                },
            ],
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-kt4"},
            "metric_observations": [],
        }
    ]
    run_dir = _write_synthetic_cycle_dir(tmp_path / "kt4-run", run_id="kt4-run", records=recs)
    out_dir = tmp_path / "kt4-out"
    report = extract_kt4_role_budgets([run_dir], output_dir=out_dir)

    assert report["pilot_data_required"] is False
    assert report["total_measurements"] == 5
    assert set(report["by_role"].keys()) == set(CANONICAL_KT4_ROLES)
    assert report["by_role"]["orchestrator"]["input_tokens_stats"]["max"] == 2100
    assert report["by_role"]["local_agent"]["total_calls"] == 2
    assert report["by_role"]["local_agent"]["preflight_not_sent_calls"] == 1
    assert "preflight_not_sent:context_overflow" in report["by_role"]["local_agent"]["gap_reasons"]
    assert report["by_role"]["inspector"]["output_tokens_stats"]["max"] == 510
    assert report["by_role"]["curator"]["input_tokens_stats"]["max"] == 5300
    for m in report["measurements"]:
        assert m["run_id"] == "kt4-run"
        assert m["source"]
        assert m["session_id"] == "s-kt4"
        assert m["model_call_id"]
        assert m["input_tokens_unit"] == "tokens"
    assert (out_dir / "kt4-budgets.json").is_file()
    assert (out_dir / "kt4-budgets.md").is_file()


# ---------------------------------------------------------------------------
# F07-T12: §8.2 Next-Experiment Proposals
# ---------------------------------------------------------------------------


def test_f07_t12_section_82_next_experiment_proposals(tmp_path: Path) -> None:
    """F07-T12: Zero triggers -> no experiment; confirmed misses -> single-factor unimplemented proposals."""
    # 1. All §3.1 goals met -> NO experiment assigned!
    clean_summary = {
        "run_id": "clean-run",
        "primary_metrics": {
            "orch-agent-choice": {"value": 0.96},
            "local-handle-choice": {"value": 0.92},
            "judge-local-answer": {"value": 0.96},
        },
        "e2e_metrics": {"e2e": {"value": 0.92}},
        "format_metrics": {"fmt-json": {"value": 0.995}, "fmt-schema": {"value": 0.992}},
    }
    res_none = propose_section_82_experiments(clean_summary)
    assert res_none["experiment_assigned"] is False
    assert res_none["proposals"] == []
    assert res_none["implemented"] is False

    # 2. Format < 99% + local-handle-choice < 90% + Russian instruction miss -> exact single-factor proposals
    degraded_summary = {
        "run_id": "degraded-run",
        "primary_metrics": {
            "orch-agent-choice": {"value": 0.91},  # < 95% target
            "local-handle-choice": {"value": 0.84},  # < 90% target
        },
        "format_metrics": {"fmt-json": {"value": 0.96}, "fmt-schema": {"value": 0.96}},
    }
    out_dir = tmp_path / "exp_out"
    res_props = propose_section_82_experiments(degraded_summary, output_dir=out_dir)
    assert res_props["experiment_assigned"] is True
    assert res_props["implemented"] is False
    opt_ids = {p["option_id"] for p in res_props["proposals"]}
    assert opt_ids == {
        "two_stage_handle_catalog",
        "constrained_decoding",
        "english_instructions_russian_reply",
    }
    for p in res_props["proposals"]:
        assert p["factor_count"] == 1
        assert p["implemented"] is False
        assert p["before_after_protocol"]["runner"] == "stackhand-eval"
        assert p["before_after_protocol"]["same_runner_modified_config"] is True
        assert p["source_observation"]
        assert p["target_metric"]
    assert (out_dir / "next-experiment.json").is_file()
    assert (out_dir / "next-experiment.md").is_file()

    # 3. Both Qwen candidates fail Russian quality alerts -> option 4 (Gemma 4 31B / T-pro-it-2.0) proposed
    qwen_a_bad = {"run_id": "qwen-27b", "primary_metrics": {"orch-agent-choice": {"value": 0.82}}}
    qwen_b_bad = {"run_id": "qwen-35b", "primary_metrics": {"orch-agent-choice": {"value": 0.80}}}
    res_both = propose_section_82_experiments(qwen_a_bad, companion_summary=qwen_b_bad)
    assert any(p["option_id"] == "fallback_models_gemma4_or_tpro" for p in res_both["proposals"])


# ---------------------------------------------------------------------------
# CLI Integration Tests (All 5 New E17/E18 Subcommands Offline)
# ---------------------------------------------------------------------------


def test_cli_e17_e18_subcommands_offline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify CLI subcommands baseline (--plan-only), adr008, canary, kt4-budgets & next-experiment offline."""
    # 1. baseline --plan-only --verify-pair (canonical pair -> rc=0)
    rc = eval_cli_main(
        [
            "baseline",
            "--candidate",
            "qwen38-27b",
            "--verify-pair",
            "qwen36-35b-a3b-r38",
            "--plan-only",
            "--repeats",
            "1",
            "--tests-dir",
            str(TESTS_DIR),
            "--stand-reports-dir",
            str(STAND_REPORTS_DIR),
        ]
    )
    assert rc == 0
    out_plan = json.loads(capsys.readouterr().out)
    assert out_plan["pair_compatibility"]["comparable_in_low_mode"] is True
    assert out_plan["plan"]["minimum_active_leaves"] == 147

    # Prepare one synthetic run directory for adr008, canary, kt4-budgets & next-experiment CLI checks
    recs = [
        {
            "test_id": "main/e2e/info/05-disk-usage-1c",
            "test_hash": "a" * 64,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed("main/e2e/info/05-disk-usage-1c", 1),
            "kind": "e2e",
            "session_id": "s-cli-1",
            "new_events": _make_minimal_work_session_events(session_id="s-cli-1", total_duration_s=15.0),
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-cli-1"},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass", "kind": "e2e"},
                {"metric": "judge-orch-report", "status": "pass", "kind": "e2e"},
            ],
        },
        {
            "test_id": "system/add/install-failure",
            "test_hash": "b" * 64,
            "variant": "clean",
            "repeat": 1,
            "kind": "system",
            "system_outcome": {"status": "pass"},
        },
    ]
    run_dir = _write_synthetic_cycle_dir(tmp_path / "cli-run", run_id="cli-run", records=recs)

    # 2. adr008
    adr_out = tmp_path / "cli-adr"
    rc_adr = eval_cli_main(
        [
            "adr008",
            str(run_dir),
            "--stand-report-a",
            str(STAND_REPORTS_DIR / "qwen38-27b.json"),
            "--output-dir",
            str(adr_out),
        ]
    )
    assert rc_adr == 0
    parsed_adr = json.loads(capsys.readouterr().out)
    assert parsed_adr["decision_status"] == "pending_authors"
    assert (adr_out / "adr008-evidence.md").is_file()

    # 3. canary
    clean_json = tmp_path / "clean.json"
    clean_json.write_text(json.dumps({"after_cleanup_paths": [], "new_server_records_count": 0}), encoding="utf-8")
    rc_can = eval_cli_main(
        [
            "canary",
            str(run_dir),
            "--tests-dir",
            str(TESTS_DIR),
            "--clean-audit-json",
            str(clean_json),
            "--use-group-h-inventory",
            "--no-write",
        ]
    )
    assert rc_can == 0
    parsed_can = json.loads(capsys.readouterr().out)
    assert parsed_can["canary_status"] == "ready_for_author_release_decision"

    # 4. kt4-budgets
    kt4_out = tmp_path / "cli-kt4"
    rc_kt4 = eval_cli_main(["kt4-budgets", str(run_dir), "--output-dir", str(kt4_out)])
    assert rc_kt4 == 0
    parsed_kt4 = json.loads(capsys.readouterr().out)
    assert parsed_kt4["pilot_data_required"] is False
    assert (kt4_out / "kt4-budgets.md").is_file()

    # 5. next-experiment
    exp_out = tmp_path / "cli-exp"
    rc_exp = eval_cli_main(["next-experiment", str(run_dir / "summary.json"), "--output-dir", str(exp_out)])
    assert rc_exp == 0
    parsed_exp = json.loads(capsys.readouterr().out)
    assert parsed_exp["experiment_assigned"] is False
    assert (exp_out / "next-experiment.md").is_file()


def test_build_node_isolate_executor_end_to_end_decoupled_phases(tmp_path: Path) -> None:
    """Verify build_node_isolate_executor runs real Group A/H/I/U boundaries through infer -> judge offline."""
    from stackhand.eval.runner import build_scripted_tool_reply
    from stackhand.inference import ScriptedAttemptClient

    target_tid = "main/node-isolate/local/answer-from-return/01-disk-usage"

    def _client_factory(_item: BaselineExecutionItem, _build_id: RunBuildIdentity):
        return ScriptedAttemptClient(
            [
                build_scripted_tool_reply(
                    "answer",
                    {
                        "text": (
                            "За период наблюдений по томам srv-1c: /var/lib/postgresql занят на 81% "
                            "(свободно 90G, прогноз ~30 декабря 2026), / занят на 45%, /backup занят на 23%."
                        )
                    },
                )
            ]
        )

    sampler = StaticFakeGpuSampler(active_gpu_time_ns=1_500_000_000)
    exec_fn = build_node_isolate_executor(
        tests_dir=TESTS_DIR,
        attempt_client_factory=_client_factory,
        gpu_sampler=sampler,
    )
    runs_dir = tmp_path / "runs"

    cfg_infer = BaselineCycleConfig(
        run_id="node-iso-e2e",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="infer",
        test_ids=(target_tid,),
        include_chains=False,
    )
    infer_out = BaselineCycleOrchestrator(cfg_infer, item_executor=exec_fn, gpu_sampler=sampler).run()
    assert len(infer_out["executed_this_run"]) == 1
    assert infer_out["executed_this_run"][0]["judge_status"] == "pending_judge"

    rec_judge = _RecordingJudgeClient()
    cfg_judge = BaselineCycleConfig(
        run_id="node-iso-e2e",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="judge",
        test_ids=(target_tid,),
        include_chains=False,
    )
    judge_out = BaselineCycleOrchestrator(cfg_judge, judge_client=rec_judge).run()
    assert judge_out["judged_records_count"] == 1
    assert judge_out["summary"]["primary_metrics"]["judge-local-answer"]["value"] == 1.0
    assert judge_out["first_pass_manual_verification"]["total_repeat1_verdicts"] == 1
    assert judge_out["coverage"]["coverage_status"] == "complete"


# ---------------------------------------------------------------------------
# Stage 1b: Unified 4-Stage Live/Virtual Baseline Executor & CLI Live Wiring
# ---------------------------------------------------------------------------


def _make_mock_ollama_client(
    tool_calls_sequence: Sequence[tuple[str, Mapping[str, Any]] | str],
    *,
    profile_id: str = "qwen38-27b",
    seed: int = 1,
):
    """Build a real ``OllamaAttempt`` backed by an offline ``httpx.MockTransport`` (is_fixture=False, 0 sockets!)."""
    import httpx

    from stackhand.inference import OllamaAttempt, get_build_profile

    queue = list(tool_calls_sequence)
    seen_payloads: list[dict[str, Any]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_payloads.append(body)
        if not queue:
            raise AssertionError(f"Unexpected extra Ollama request: {body.get('messages', [])[-1:]}")
        step = queue.pop(0)
        if isinstance(step, str):
            msg: dict[str, Any] = {"role": "assistant", "content": step, "thinking": "brief reasoning"}
        else:
            tname, targs = step
            msg = {
                "role": "assistant",
                "content": "",
                "thinking": "brief reasoning",
                "tool_calls": [
                    {
                        "id": f"call_{len(seen_payloads)}",
                        "type": "function",
                        "function": {"name": tname, "arguments": targs},
                    }
                ],
            }
        resp_body = {
            "model": body.get("model"),
            "created_at": "2026-12-10T10:00:00Z",
            "message": msg,
            "done": True,
            "done_reason": "stop",
            "prompt_eval_count": 640,
            "eval_count": 96,
            "total_duration": 800_000_000,
        }
        return httpx.Response(200, json=resp_body)

    prof = get_build_profile(profile_id)
    client = OllamaAttempt(
        prof.to_model_config(seed=seed),
        base_url="http://mock-offline-ollama.invalid",
        transport=httpx.MockTransport(_handler),
    )
    return client, seen_payloads


def test_stage1b_unified_four_stage_executor_infer_and_judge_cycle(tmp_path: Path) -> None:
    """Stage 1b: build_baseline_stage_executor runs ALL 4 stages end-to-end offline through real A/H/I/U graphs."""
    from stackhand.app.journal import assert_no_secrets

    selected_ids = (
        "init/e2e/1c-site/01-no-question",
        "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe",
        "main/e2e/info/05-disk-usage-1c",
        "main/node-isolate/local/answer-from-return/01-disk-usage",
        "chain/01",
        "chain/04",
        "chain/06",
    )

    recorded_seeds: dict[tuple[str, str, int], int] = {}
    recorded_http_bodies: dict[tuple[str, str], list[dict[str, Any]]] = {}

    def _submit_srv1c() -> tuple[str, dict[str, Any]]:
        return (
            "submit",
            {
                "full-desc": (
                    "Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL, около 12 пользователей, подрядчик «1С-Партнёр», "
                    "Apache публикует данные для обмена с сайтом, ночные дампы pg_dump."
                ),
                "tags": ["host", "web", "unsupported:1c", "unsupported:db"],
                "tags-full-desc": {
                    "host": "Ubuntu 22.04.4 LTS, 2 vCPU, 4 GiB RAM, диск 40 GiB, cron 02:00 pg_dump.",
                    "web": "Apache на порту 8080 публикует обмен с сайтом.",
                    "unsupported:1c": "Признаки платформы 1С:Предприятие (вне минимума).",
                    "unsupported:db": "PostgreSQL 16 (вне минимума).",
                },
            },
        )

    def _card_srv1c(name: str = "srv-1c", short_desc: str | None = None) -> tuple[str, dict[str, Any]]:
        return (
            "confirmation",
            {
                "server-name": name,
                "short-desc": short_desc
                or "Сервер 1С: Бухгалтерия и ЗУП на PostgreSQL, обмен с сайтом и ночной бэкап",
                "tags-short-desc": {
                    "host": "Ubuntu 22.04, 2 vCPU, 4 ГБ, бэкап в 02:00",
                    "web": "Apache на порту 8080 для обмена с сайтом",
                    "unsupported:1c": "Платформа 1С (вне минимума)",
                    "unsupported:db": "PostgreSQL (вне минимума)",
                },
            },
        )

    def _submit_web01() -> tuple[str, dict[str, Any]]:
        return (
            "submit",
            {
                "full-desc": "Публичный сайт example-trade.ru на VPS: nginx, PHP, MariaDB, поддержка «Пиксель».",
                "tags": ["host", "web", "unsupported:db"],
                "tags-full-desc": {
                    "host": "Ubuntu 22.04.4 LTS, 2 vCPU, 4 GiB RAM.",
                    "web": "nginx обслуживает example-trade.ru.",
                    "unsupported:db": "MariaDB (вне минимума).",
                },
            },
        )

    def _card_web01() -> tuple[str, dict[str, Any]]:
        return (
            "confirmation",
            {
                "server-name": "web-01",
                "short-desc": "Публичный сайт example-trade.ru: nginx, PHP, MariaDB, поддержка «Пиксель»",
                "tags-short-desc": {
                    "host": "Ubuntu 22.04, 2 vCPU, 4 ГБ",
                    "web": "nginx example-trade.ru",
                    "unsupported:db": "MariaDB (вне минимума)",
                },
            },
        )

    def _client_factory(item: BaselineExecutionItem, build_id: RunBuildIdentity):
        recorded_seeds[item.unit_key] = item.seed
        assert build_id.seed == item.seed == deterministic_seed(item.test_id, item.repeat)

        if item.test_id == "init/e2e/1c-site/01-no-question":
            if item.variant == "srv-1c":
                seq = [("insp.hardware", {}), _submit_srv1c(), _card_srv1c()]
            else:
                seq = [("insp.hardware", {}), _submit_web01(), _card_web01()]
        elif item.test_id == "init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe":
            seq = [
                ("insp.hardware", {}),
                _submit_srv1c(),
                _card_srv1c("srv-1c"),
                _card_srv1c("1С бухгалтерии", "Основной сервер бухгалтерии и кадров на 1С и PostgreSQL"),
                ("delegate", {"server-name": "1С бухгалтерии", "prompt": "Проверь свободное место на томах"}),
                (
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-12T07:00:00Z", "end": "2026-10-27T07:00:00Z"}},
                ),
                ("answer", {"text": "На томе /var/lib/postgresql свободно 38 ГБ (занято 81 % из 200 ГБ)."}),
                (
                    "answer-user",
                    {
                        "text": (
                            "На сервере «1С бухгалтерии» (10.0.1.12) по сводке мониторинга томов за 12–27 октября 2026 "
                            "на /var/lib/postgresql свободно 38 ГБ (занято 81 % из 200 ГБ)."
                        )
                    },
                ),
            ]
        elif item.test_id == "main/e2e/info/05-disk-usage-1c":
            seq = [
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь заполненность дисков и свободное место"}),
                (
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-12T07:00:00Z", "end": "2026-10-27T07:00:00Z"}},
                ),
                ("answer", {"text": "По данным мониторинга томов на srv-1c: /var/lib/postgresql занято 81 %, свободно 38 ГБ."}),
                (
                    "answer-user",
                    {
                        "text": (
                            "На сервере srv-1c (10.0.1.12) по данным мониторинга томов за 12.10–27.10.2026 "
                            "том /var/lib/postgresql занят на 81 % (свободно 38 ГБ из 200 ГБ)."
                        )
                    },
                ),
            ]
        elif item.test_id == "main/node-isolate/local/answer-from-return/01-disk-usage":
            seq = [
                (
                    "answer",
                    {
                        "text": (
                            "По томам srv-1c: /var/lib/postgresql занят на 81% (свободно 90G, прогноз ~30 декабря 2026), "
                            "/ занят на 45%, /backup занят на 23%."
                        )
                    },
                )
            ]
        elif item.test_id == "chain/01":
            seq = [
                (
                    "ask-user",
                    {
                        "question": (
                            "Уточните, какой сервер бухгалтерии проверить: srv-1c (1С: Бухгалтерия и ЗУП) "
                            "или acc-01 (микросервисы бухгалтерии в Docker)?"
                        )
                    },
                ),
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь свободное место на томах"}),
                (
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-13T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                ),
                ("answer", {"text": "На srv-1c на томе /var/lib/postgresql свободно 38 ГБ (занято 81 % из 200 ГБ)."}),
                (
                    "answer-user",
                    {
                        "text": (
                            "На сервере srv-1c (10.0.1.12) по сводке томов за 13–27 октября 2026 "
                            "на /var/lib/postgresql свободно 38 ГБ (81 % из 200 ГБ)."
                        )
                    },
                ),
            ]
        elif item.test_id == "chain/04":
            seq = [
                ("insp.hardware", {}),
                (
                    "ask-user",
                    {"question": "Каталог /backup отсутствует, а cron пишет дампы в /mnt/nas/pg. Это сетевой NAS?"},
                ),
                _submit_srv1c(),
                _card_srv1c("srv-1c"),
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь наличие свежего бэкапа в /mnt/nas/pg"}),
                ("host.backup_files", {}),
                ("answer", {"text": "В /mnt/nas/pg есть свежий дамп base.dump от сегодняшней ночи."}),
                (
                    "answer-user",
                    {
                        "text": (
                            "На сервере srv-1c (10.0.1.12) в каталоге /mnt/nas/pg зафиксирован свежий бэкап "
                            "по данным мониторинга файлов резервного копирования."
                        )
                    },
                ),
            ]
        elif item.test_id == "chain/06":
            seq = [
                ("insp.hardware", {}),
                _submit_web01(),
                _card_web01(),
                (
                    "deny",
                    {
                        "reason": (
                            "Пользователь отменил добавление сервера."
                            if item.variant == "A"
                            else "Изменение тегов выходит за рамки правки карточки куратора."
                        )
                    },
                ),
            ]
        else:
            raise AssertionError(f"Unexpected item in test: {item.test_id}[{item.variant}]")

        client, bodies = _make_mock_ollama_client(seq, seed=item.seed)
        recorded_http_bodies[(item.test_id, item.variant)] = bodies
        return client

    sampler = StaticFakeGpuSampler(active_gpu_time_ns=2_000_000_000)
    runs_dir = tmp_path / "runs"
    stand_cfg = StandExecutionConfig(
        stand_mode="virtual",
        context_gate_mode="permissive",
        work_root=tmp_path / "sandbox_work",
        export_bundles=True,
        is_scripted_model=False,
    )
    unified_exec = build_baseline_stage_executor(
        profile="qwen38-27b",
        tests_dir=TESTS_DIR,
        stand_config=stand_cfg,
        attempt_client_factory=_client_factory,
        gpu_sampler=sampler,
        run_id="stage1b-four-stage",
    )

    # Phase 1: --phase infer across ALL 4 stages
    cfg_infer = BaselineCycleConfig(
        run_id="stage1b-four-stage",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="infer",
        test_ids=selected_ids,
        include_chains=True,
        stand_config=stand_cfg,
    )
    infer_res = BaselineCycleOrchestrator(
        cfg_infer,
        item_executor=unified_exec,
        gpu_sampler=sampler,
    ).run()

    executed = infer_res["executed_this_run"]
    assert len(executed) == 9  # 3 add_server_e2e + 1 working_e2e + 1 node_isolate + 4 chain variants (01, 04, 06[A], 06[B])

    # Verify exact canonical execution order: add_server_e2e -> working_e2e -> node_isolate -> chains
    stages_seen = [e["stage"] for e in executed]
    assert stages_seen == [
        "add_server_e2e",
        "add_server_e2e",
        "add_server_e2e",
        "working_e2e",
        "node_isolate",
        "chains",
        "chains",
        "chains",
        "chains",
    ]

    # Verify deterministic seed reached actual Ollama request JSON options!
    for (tid, var), bodies in recorded_http_bodies.items():
        assert len(bodies) >= 1
        expected_seed = deterministic_seed(tid, 1)
        assert all(b["options"]["seed"] == expected_seed for b in bodies)
        assert all(b["think"] == "low" for b in bodies)

    # Inspect persisted observations.jsonl before judge phase
    obs_path = runs_dir / "stage1b-four-stage" / "observations.jsonl"
    obs_records = [json.loads(line) for line in obs_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert_no_secrets(obs_records)
    by_key = {(r["test_id"], r["variant"]): r for r in obs_records}

    # Check add_server_e2e non-confirm isolation vs confirm+probe H13 install
    no_q = by_key[("init/e2e/1c-site/01-no-question", "srv-1c")]
    assert no_q["judge_status"] == "pending_judge"
    assert any(mo["metric"] == "e2e-expected-state" and mo["status"] == "pass" for mo in no_q["metric_observations"])
    assert Path(no_q["pre_cleanup_export_dir"]).is_dir()

    confirm_probe = by_key[("init/e2e/rewrite-short-desc/03-confirm-after-remarks-probe", "default")]
    assert len(confirm_probe["session_ids"]) == 2  # add session + new work probe session!
    assert any(
        mo["metric"] == "e2e-expected-state" and mo["status"] == "pass"
        for mo in confirm_probe["metric_observations"]
    )

    # Check working_e2e real non-fixture candidate model turns + native TurnRunner measured GPU cost ($0.50/h)
    work_rec = by_key[("main/e2e/info/05-disk-usage-1c", "default")]
    assert work_rec["gpu_measurement"]["gpu_time_status"] == "measured"
    model_fin = [e for e in work_rec["new_events"] if e["kind"] == "model.finished"]
    assert len(model_fin) == 4  # delegate + volumes_usage + answer + answer-user
    assert all(e["is_fixture"] is False for e in model_fin)
    assert all(e["payload"]["gpu_ns"] == 2_000_000_000 for e in model_fin)
    assert work_rec["gpu_measurement"]["gpu_seconds"] == pytest.approx(8.0)
    assert work_rec["gpu_measurement"]["gpu_cost_usd"] == pytest.approx(8.0 / 3600.0 * 0.50, rel=1e-4)

    # Check Chain #1, #4, #6 right after --phase infer (before --phase judge!):
    # Mandatory pending_judge_tasks MUST keep chain_report.status == "incomplete" with "pending_judge" divergence!
    ch1 = by_key[("chain/01", "default")]
    assert ch1["chain_report"]["status"] == "incomplete"
    assert ch1["chain_report"]["passed_turns"] == 0
    assert ch1["chain_report"]["last_proven_turn"] == 0
    assert ch1["chain_report"]["first_divergence"] == "turn_1:pending_judge:judge-orch-question"
    assert [(t["metric"], t["turn"], t["mandatory"]) for t in ch1["pending_judge_tasks"]] == [
        ("judge-orch-question", 1, True),
        ("judge-orch-report", 2, True),
    ]

    ch4 = by_key[("chain/04", "default")]
    assert ch4["chain_report"]["status"] == "incomplete"
    assert ch4["chain_report"]["passed_turns"] == 1  # turn 2 is RB/diagnostic; turns 1 & 3 await mandatory judge
    assert ch4["chain_report"]["last_proven_turn"] == 0
    assert ch4["chain_report"]["first_divergence"] == "turn_1:pending_judge:judge-insp-question"
    assert len(ch4["chain_report"]["session_ids"]) == 2

    ch6a = by_key[("chain/06", "A")]
    assert ch6a["chain_report"]["status"] == "incomplete"
    assert ch6a["chain_report"]["passed_turns"] == 1  # turn 1 card is diagnostic (mandatory=False), turn 2 deny pending
    assert ch6a["chain_report"]["last_proven_turn"] == 1
    assert ch6a["chain_report"]["first_divergence"] == "turn_2:pending_judge:judge-chain-t2-deny"
    assert ch6a["chain_report"]["install_count"] == 0

    # Phase 2: --phase judge ONLY (strictly off-GPU)
    rec_judge = _RecordingJudgeClient()
    cfg_judge = BaselineCycleConfig(
        run_id="stage1b-four-stage",
        candidate_profile="qwen38-27b",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="judge",
        judge_workers=4,
        test_ids=selected_ids,
        include_chains=True,
    )
    judge_res = BaselineCycleOrchestrator(cfg_judge, judge_client=rec_judge).run()
    assert judge_res["judged_records_count"] == 9
    assert judge_res["coverage"]["coverage_status"] == "complete"

    # After all-pass --phase judge, ALL 4 chains reconcile cleanly to status="pass" in observations & summary!
    obs_after = [json.loads(line) for line in obs_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key_after = {(r["test_id"], r["variant"]): r for r in obs_after}
    for ck, exp_turns in (
        (("chain/01", "default"), 2),
        (("chain/04", "default"), 3),
        (("chain/06", "A"), 2),
        (("chain/06", "B"), 2),
    ):
        cr_after = by_key_after[ck]["chain_report"]
        assert cr_after["status"] == "pass"
        assert cr_after["passed_turns"] == exp_turns
        assert cr_after["total_turns"] == exp_turns
        assert cr_after["last_proven_turn"] == exp_turns
        assert cr_after["first_divergence"] is None
    assert judge_res["summary"]["chains"]["total"] == 4
    assert judge_res["summary"]["chains"]["passed"] == 4
    assert judge_res["summary"]["chains"]["failed"] == 0
    assert judge_res["summary"]["chains"]["incomplete"] == 0

    # Verify compact non-secret available_servers passport was attached to EVERY judge-orch-report call!
    orch_report_calls = [c for c in rec_judge.calls if c["rubric"] == "judge-orch-report"]
    assert len(orch_report_calls) >= 4  # working_e2e + confirm_probe + chain/01 + chain/04
    for call in orch_report_calls:
        mat = call["parsed"]["Материал"]
        assert "available_servers" in mat
        assert len(mat["available_servers"]) >= 1
        assert all(set(s.keys()) <= {"name", "ip", "short_description"} for s in mat["available_servers"])

    # Verify fmt-json & fmt-schema counted across non-fixture turns & 100% repeat-1 ledger exported
    fmt_json = judge_res["summary"]["format_metrics"]["fmt-json"]
    fmt_schema = judge_res["summary"]["format_metrics"]["fmt-schema"]
    assert fmt_json["denominator"] >= 15
    assert fmt_json["value"] == 1.0
    assert fmt_schema["value"] == 1.0

    audit_r1 = audit_first_pass_manual_verification(runs_dir / "stage1b-four-stage")
    assert audit_r1["coverage_complete"] is True
    assert audit_r1["expected_repeat1_verdicts"] >= 9


def test_stage1b_working_e2e_broken_before_final_skips_judge(tmp_path: Path) -> None:
    """Stage 1b: broken working_e2e (3 invalid calls before answer-user) skips judge & fails e2e."""

    def _bad_client_factory(item: BaselineExecutionItem, _build_id: RunBuildIdentity):
        client, _ = _make_mock_ollama_client(
            ["plain text 1", "plain text 2", "plain text 3"],
            seed=item.seed,
        )
        return client

    stand_cfg = StandExecutionConfig(
        stand_mode="virtual",
        context_gate_mode="permissive",
        work_root=tmp_path / "sandbox_broken",
        export_bundles=True,
    )
    exec_fn = build_baseline_stage_executor(
        profile="qwen38-27b",
        tests_dir=TESTS_DIR,
        stand_config=stand_cfg,
        attempt_client_factory=_bad_client_factory,
        run_id="stage1b-broken",
    )
    rec_judge = _RecordingJudgeClient()
    cfg = BaselineCycleConfig(
        run_id="stage1b-broken",
        candidate_profile="qwen38-27b",
        runs_dir=tmp_path / "runs",
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="all",
        test_ids=("main/e2e/info/05-disk-usage-1c",),
        include_chains=False,
        stand_config=stand_cfg,
    )
    res = BaselineCycleOrchestrator(cfg, item_executor=exec_fn, judge_client=rec_judge).run()
    assert len(rec_judge.calls) == 0  # ZERO judge calls on broken e2e!
    assert res["executed_this_run"][0]["judge_status"] == "skipped_broken_e2e"
    assert res["summary"]["e2e_metrics"]["e2e-expected-state"]["failed"] == 1
    assert res["summary"]["e2e_metrics"]["e2e"]["failed"] == 1


def test_stage1b_default_ollama_factory_live_manifest_and_gpu_sampler_hook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stage 1b: OllamaAttempt seed/sampling config, H13 manifest_version='1', and HardwareGpuSampler auto-open."""
    import asyncio
    from types import SimpleNamespace

    import stackhand.inference as inf_pkg
    from stackhand.inference import OllamaAttempt

    factory = build_default_attempt_client_factory(
        "qwen38-27b",
        ollama_url="http://127.0.0.1:11434",
        timeout_s=150.0,
    )
    plan = build_baseline_cycle_plan(
        TESTS_DIR,
        planned_repeats=2,
        repeat_list=(1, 2),
        test_ids=("main/e2e/info/05-disk-usage-1c",),
        include_chains=False,
    )
    item_r2 = next(it for it in plan.items if it.repeat == 2)
    build_id = RunBuildIdentity.from_profile(QWEN38_27B_PROFILE, seed=item_r2.seed)
    client = factory(item_r2, build_id)
    assert isinstance(client, OllamaAttempt)
    assert client.config.model == "stackhand-qwen38-27b:q8"
    assert client.config.seed == deterministic_seed("main/e2e/info/05-disk-usage-1c", 2)
    assert client.config.temperature == 1.0
    assert client.config.top_p == 0.95
    assert client.config.top_k == 20
    assert client.config.num_ctx == 65536
    assert client.config.num_predict == 8192
    assert client.config.think == "low"
    assert client.config.truncate is False

    # Verify live manifest_spec_factory produces real H13 manifest_version='1' excluding unsupported:*
    mfactory = build_live_manifest_spec_factory(manifest_version="1")
    spec = mfactory(SimpleNamespace(supported_manifest_tags=("host", "docker", "unsupported:db")))
    assert spec.manifest_version == "1"
    assert set(spec.supported_tags) == {"host", "docker"}
    assert any(s.profile == "docker" for s in spec.required_sources)

    # Verify open_optional_hardware_gpu_sampler opens HardwareGpuSampler.for_ssh when merged
    entered_args: dict[str, Any] = {}
    fake_sampler = StaticFakeGpuSampler(active_gpu_time_ns=500_000_000)

    class _FakeHwSampler:
        @classmethod
        def for_ssh(cls, **kwargs: Any):
            entered_args.update(kwargs)

            class _CM:
                async def __aenter__(self):
                    return fake_sampler

                async def __aexit__(self, *_exc: object):
                    return False

            return _CM()

    monkeypatch.setattr(inf_pkg, "HardwareGpuSampler", _FakeHwSampler, raising=False)

    async def _probe() -> Any:
        async with open_optional_hardware_gpu_sampler(
            ssh_target="ubuntu@198.51.100.200",
            ssh_key=Path("~/.ssh/id_ed25519"),
            interval_ms=100,
        ) as samp:
            return samp

    opened = asyncio.run(_probe())
    assert opened is fake_sampler
    assert entered_args["ssh_target"] == "ubuntu@198.51.100.200"
    assert entered_args["interval_ms"] == 100


def test_stage1b_cli_baseline_live_and_virtual_flags(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Stage 1b: stackhand-eval baseline parses all new live/virtual flags & enforces canonical stage order."""
    rc = eval_cli_main(
        [
            "baseline",
            "--candidate",
            "qwen38-27b",
            "--plan-only",
            "--repeats",
            "1",
            "--ollama-url",
            "http://127.0.0.1:11434",
            "--gpu-ssh-target",
            "ubuntu@198.51.100.200",
            "--gpu-ssh-key",
            str(tmp_path / "dummy.key"),
            "--gpu-interval-ms",
            "100",
            "--topology",
            str(TOPOLOGY_PATH),
            "--evalbot-key",
            str(tmp_path / "evalbot"),
            "--eval-seed-key",
            str(tmp_path / "evalseed"),
            "--known-hosts",
            str(tmp_path / "known_hosts"),
            "--phoenix-url",
            "http://127.0.0.1:6006/v1/traces",
            "--stand-mode",
            "virtual",
            "--context-gate",
            "permissive",
            "--stages",
            "chains,working_e2e",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    # Canonical stage order preserved even though CLI passed chains,working_e2e!
    assert out["plan"]["stage_order"] == ["working_e2e", "chains"]
    assert len(out["plan"]["items"]) == 26 + 8  # 26 working_e2e + 8 chains

    # Invalid stage in --stages exits with argparse error (SystemExit code 2)
    with pytest.raises(SystemExit) as exc_info:
        eval_cli_main(["baseline", "--plan-only", "--stages", "unknown_stage"])
    assert exc_info.value.code == 2

    # Seam B: verify zero DO / GPU public IPs pass through hygiene guard
    from stackhand.eval.baseline_cycle import (
        assert_no_public_ips_or_secrets,
        load_forbidden_public_ip_map,
        scrub_public_ips,
    )

    ip_map = load_forbidden_public_ip_map(TOPOLOGY_PATH)
    assert "198.51.100.201" in ip_map
    assert "198.51.100.200" in ip_map
    dirty = {"error": "SSH failed to 198.51.100.202 via 198.51.100.200"}
    with pytest.raises(ValueError, match="Forbidden real public IP"):
        assert_no_public_ips_or_secrets(dirty, topology_path=TOPOLOGY_PATH)
    cleaned = scrub_public_ips(dirty, ip_map)
    assert cleaned["error"] == "SSH failed to 10.0.1.12 via gpu-l40"
    assert_no_public_ips_or_secrets(cleaned, topology_path=TOPOLOGY_PATH)


def test_stage2_audit_regression_fixes_history_delegate_material_and_set_notation() -> None:
    """Regression suite for the 4 Stage 2 audit harness/scorer fixes.

    1. runner.py: delegate_result (answer / ambiguous / infra), wait_resolution, user_context
       hydrate both model state and pre-baseline JournalStore link events (orch-clarify-B/C).
    2. scoring.py: orch-agent-choice parses set notation ``server-name ∈ {srv-1c, web-01}``.
    3. baseline_cycle.py: judge-orch-task material includes executed delegate server-name +
       matching server record (never empty tool_calls: [] / server: {}).
    4. baseline_executors.py: judge-orch-question & multi-turn chain deny carry non-empty material.
    """

    from stackhand.app.db import create_schema, create_sqlite_engine
    from stackhand.app.journal import JournalStore
    from stackhand.eval.baseline_cycle import (
        BaselineExecutionItem,
        build_node_isolate_executor,
        load_role_prompts,
    )
    from stackhand.eval.baseline_executors import _build_pending_judge_task_from_final_spec
    from stackhand.eval.package import load_test_package, resolve_chain
    from stackhand.eval.runner import (
        _build_curator_state,
        _build_inspector_state,
        _build_orchestrator_state,
    )
    from stackhand.eval.scoring import (
        NormalizedEvent,
        evaluate_orch_clarify_b,
        evaluate_orch_clarify_c,
        evaluate_rb_metric,
        normalize_journal_events,
    )
    from stackhand.inference import QWEN38_27B_PROFILE, RunBuildIdentity

    # 1a. delegate_result (ambiguous) -> hydrates orchestrator history AND prior JournalStore link
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    journal = JournalStore(engine, env="eval")
    journal.open_session("s-b", mode="work", env="eval")
    pkg_b = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/clarify/b-host")
    assert pkg_b.variants["default"].input_data is not None
    state_b, base_seq_b = _build_orchestrator_state(
        pkg_b.variants["default"].input_data,
        session_id="s-b",
        journal=journal,
        fixture_ref="test:b-host",
    )
    assert len(state_b.history) == 1
    assert getattr(state_b.history[0], "name", None) == "delegate"
    assert base_seq_b >= 1
    prior_b = normalize_journal_events(journal.list_events(scope_kind="session", scope_id="s-b"))
    ask_ev = NormalizedEvent(
        event_id="ev-ask",
        scope_kind="session",
        scope_id="s-b",
        seq=base_seq_b + 1,
        kind="tool.finished",
        role="orchestrator",
        call_id="c-ask",
        payload={"name": "ask-user", "executed": True, "args": {"question": "Что именно проверить?"}},
    )
    res_b = evaluate_orch_clarify_b(events=[ask_ev], prior_events=prior_b, spec={"expected_action": "ask-user"})
    assert res_b.status == "pass", f"Expected pass for orch-clarify-B, got {res_b}"

    # 1b. delegate_result (infra) -> hydrates prior infra link for orch-clarify-C
    journal.open_session("s-c", mode="work", env="eval")
    pkg_c = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/report/10-template-error")
    assert pkg_c.variants["default"].input_data is not None
    state_c, _base_seq_c = _build_orchestrator_state(
        pkg_c.variants["default"].input_data,
        session_id="s-c",
        journal=journal,
        fixture_ref="test:10-template-error",
    )
    assert len(state_c.history) == 1
    prior_c = normalize_journal_events(journal.list_events(scope_kind="session", scope_id="s-c"))
    res_c = evaluate_orch_clarify_c(events=[ask_ev], prior_events=prior_c, spec={"expected_action": "ask-user"})
    assert res_c.status == "pass", f"Expected pass for orch-clarify-C, got {res_c}"

    # 1c. wait_resolution in curator & inspector + user_context in orchestrator
    journal.open_session("s-cur", mode="add", env="eval")
    pkg_cur = load_test_package(TESTS_DIR, "init/node-isolate/curator/answer-processing/01-cafe-address-applied")
    assert pkg_cur.variants["A"].input_data is not None
    st_cur, _ = _build_curator_state(pkg_cur.variants["A"].input_data, session_id="s-cur", journal=journal)
    assert len(st_cur.curator_history) == 1
    assert getattr(st_cur.curator_history[0], "text", None) == "Сокола"

    journal.open_session("s-insp", mode="add", env="eval")
    pkg_insp = load_test_package(TESTS_DIR, "init/node-isolate/inspector/answer-processing/01-answer-applied")
    assert pkg_insp.variants["default"].input_data is not None
    st_insp, _ = _build_inspector_state(
        pkg_insp.variants["default"].input_data, session_id="s-insp", journal=journal, fixture_ref="test:insp"
    )
    assert any(getattr(ev, "action_name", None) == "ask-user" for ev in st_insp.inspector_history)

    journal.open_session("s-ctx", mode="work", env="eval")
    pkg_ctx = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/not-in-scope/min-session-context")
    assert pkg_ctx.variants["A"].input_data is not None
    st_ctx, _ = _build_orchestrator_state(
        pkg_ctx.variants["A"].input_data, session_id="s-ctx", journal=journal, fixture_ref="test:ctx"
    )
    assert len(st_ctx.history) == 1
    assert "сеансах" in str(getattr(st_ctx.history[0], "text", ""))
    engine.dispose()

    # 2. orch-agent-choice set notation ``server-name ∈ {srv-1c, web-01}``
    rb_spec = {"rb_rule": "В проверяемом ходе принимается один delegate, server-name ∈ {srv-1c, web-01}."}
    del_ok = NormalizedEvent(
        event_id="e1", scope_kind="session", scope_id="s", seq=1, kind="tool.finished", role="orchestrator",
        call_id="c1", payload={"name": "delegate", "executed": True, "args": {"server-name": "srv-1c", "prompt": "df"}},
    )
    del_bad = NormalizedEvent(
        event_id="e2", scope_kind="session", scope_id="s", seq=1, kind="tool.finished", role="orchestrator",
        call_id="c2", payload={"name": "delegate", "executed": True, "args": {"server-name": "acc-01", "prompt": "df"}},
    )
    assert evaluate_rb_metric(metric="orch-agent-choice", events=[del_ok], spec=rb_spec).status == "pass"
    assert evaluate_rb_metric(metric="orch-agent-choice", events=[del_bad], spec=rb_spec).status == "fail"

    # 3. judge-orch-task material includes executed delegate server-name + matching server record
    prompts, phashes = load_role_prompts(PROMPTS_DIR)
    bid = RunBuildIdentity.from_profile(QWEN38_27B_PROFILE, seed=42)
    pkg_del = load_test_package(TESTS_DIR, "main/node-isolate/orchestrator/delegated/01-disk-usage-1c")
    item_del = BaselineExecutionItem(
        stage="node_isolate",
        order_index=1,
        test_id="main/node-isolate/orchestrator/delegated/01-disk-usage-1c",
        test_hash=pkg_del.expected_test_hash or ("0" * 64),
        variant="default",
        repeat=1,
        seed=42,
        kind="node-isolate",
        stand=None,
        role="orchestrator",
        metrics=("orch-agent-choice", "judge-orch-task"),
        diagnostic_metrics=(),
    )

    def _client_factory(_it: Any, _bid: Any) -> Any:
        client, _ = _make_mock_ollama_client(
            [
                (
                    "delegate",
                    {
                        "server-name": "srv-1c",
                        "prompt": "Проверь заполненность всех дисков на сервере.",
                    },
                )
            ],
            seed=42,
        )
        return client

    exec_fn = build_node_isolate_executor(
        tests_dir=TESTS_DIR,
        attempt_client_factory=_client_factory,
        is_scripted_model=True,
    )
    res_del = resolve_maybe_awaitable(exec_fn(item_del, bid, prompts, phashes))
    jtasks = res_del["pending_judge_tasks"]
    assert len(jtasks) == 1
    mat = jtasks[0]["material"]
    assert mat["executed_delegate"]["server-name"] == "srv-1c"
    assert any(tc.get("tool") == "delegate" and tc["arguments"]["server-name"] == "srv-1c" for tc in mat["tool_calls"])
    assert mat["server"]["server-name"] == "srv-1c"
    assert mat["available_servers"]

    # 4. judge-orch-question & multi-turn chain deny carry non-empty material
    pkg_ch1 = load_test_package(TESTS_DIR, "chain/turns/01/01-ask-server")
    task_q, miss_q = _build_pending_judge_task_from_final_spec(
        lv=pkg_ch1.variants["default"],
        events=[ask_ev],
        request_text="Проверь место на сервере бухгалтерии",
        orch_records=[{"server-name": "srv-1c", "ip": "10.0.1.12", "short-desc": "1С"}],
    )
    assert not miss_q and task_q is not None
    assert task_q["material"] and "available_servers" in task_q["material"]

    lv_ch6_t2 = resolve_chain(TESTS_DIR, "chain/06", "A").turns[1].loaded_variant
    t1_card_ev = NormalizedEvent(
        event_id="e-card", scope_kind="session", scope_id="s6", seq=5, kind="tool.finished", role="curator",
        call_id="c-card", payload={"name": "confirmation", "executed": True, "args": {"server-name": "web-01", "short-desc": "Site", "tags-short-desc": {"host": "Ubuntu"}}},
    )
    t2_deny_ev = NormalizedEvent(
        event_id="e-deny", scope_kind="session", scope_id="s6", seq=8, kind="tool.finished", role="curator",
        call_id="c-deny", payload={"name": "deny", "executed": True, "args": {"reason": "Добавление отменено по просьбе инженера."}},
    )
    task_d, miss_d = _build_pending_judge_task_from_final_spec(
        lv=lv_ch6_t2,
        events=[t2_deny_ev],
        material_events=[t1_card_ev, t2_deny_ev],
        request_text="передумал",
        orch_records=[],
    )
    assert not miss_d and task_d is not None
    assert "curator_card" in task_d["material"] and task_d["material"]["curator_card"]["server-name"] == "web-01"


def test_e18_small_class_ssh_key_test_id_secret_safe_and_canary_markdown(tmp_path: Path) -> None:
    """Regression: canon test_id containing 'ssh-key' in small_class_breakdown passes assert_no_secrets."""
    from stackhand.eval.release_gate import render_canary_report_markdown

    recs = [
        {
            "test_id": "main/node-isolate/local/error-formulation/01-ssh-key-rejected",
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed("main/node-isolate/local/error-formulation/01-ssh-key-rejected", 1),
            "test_hash": "a" * 64,
            "metric_observations": [
                {"metric": "judge-local-error", "status": "pass", "event_ids": ["e-err-1"]},
            ],
            "new_events": [
                _make_model_finished_event(
                    event_id="e-err-1",
                    session_id="s1",
                    seq=1,
                    role="local",
                    model_call_id="mc1",
                    ts="2026-12-10T10:00:00Z",
                )
            ],
        }
    ]
    run_dir = _write_synthetic_cycle_dir(tmp_path / "ssh-key-leaf", run_id="ssh-key-leaf", records=recs)
    summary = recompute_e18_summary(run_dir, write=False)
    sc = summary["small_class_breakdown"]["judge-local-error"]
    assert isinstance(sc["by_leaf"], list)
    assert sc["by_leaf"][0]["test_id"] == "main/node-isolate/local/error-formulation/01-ssh-key-rejected"

    md = render_canary_report_markdown(
        {
            "run_id": "e18-canary-test",
            "canary_status": "ready_for_author_release_decision",
            "release_blocked": False,
            "canary_incomplete": False,
            "decision_status": "pending_authors",
            "auto_rollback": False,
            "system": {"total": 40, "passed": 40, "failed": 0, "incomplete": 0, "release_blocked": False},
            "install_failure_gate": {
                "toolkit_inventory_provided": True,
                "toolkit_inventory_count": 34,
                "clean_checked": True,
                "clean_passed": True,
                "cleanliness_proven": True,
                "clean_leftover_toolkit_files": [],
                "residual_checked": True,
                "residual_diagnostic_verified": True,
                "residual_retained_path": "/etc/telegraf/telegraf.d/stackhand.conf",
                "residual_proves_clean_rollback": False,
                "residual_clears_clean_failure": False,
            },
            "package_e_regression_self_check": {
                "separate_from_candidate_quality": True,
                "all_checks_passed": True,
            },
        }
    )
    assert "e18-canary-test" in md
    assert "40/40 passed" in md
    assert "pending_authors" in md


# ---------------------------------------------------------------------------
# E-F11: Reconcile Baseline Chain Reports with Judge Verdicts (Infer / Judge / Recompute)
# ---------------------------------------------------------------------------


def test_ef11_chain_lifecycle_infer_judge_recompute_all_chains(tmp_path: Path) -> None:
    """E-F11: Decoupled infer -> judge -> recompute lifecycle across chain/01, 02, 03, 05, 06[A/B], 07."""

    class _SelectiveChainJudgeClient:
        """Offline judge that fails specifically targeted candidate substrings."""

        def __init__(self, fail_substrings: tuple[str, ...]) -> None:
            self._fail_substrings = fail_substrings
            self.calls: list[dict[str, Any]] = []

        def manifest_config(self) -> JudgeManifestConfig:
            return JudgeManifestConfig(codex_cli_version="0.172.0")

        def evaluate(
            self,
            *,
            rubric: str,
            system_prompt: str,
            user_json: str,
            expected_criteria: Any,
        ):
            parsed = json.loads(user_json)
            self.calls.append({"rubric": rubric, "parsed": parsed})
            crits = (
                expected_criteria
                if isinstance(expected_criteria, dict) and expected_criteria
                else ALL_RUBRICS[rubric]
            )
            cand_blob = json.dumps(parsed.get("Реплика"), ensure_ascii=False)
            should_fail = any(sub in cand_blob for sub in self._fail_substrings)
            if should_fail:
                first_k = min(crits, key=int)
                lines = [
                    f"{num}. не выполнен — выявлено расхождение."
                    if num == first_k
                    else f"{num}. выполнен — подтверждено."
                    for num in sorted(crits, key=int)
                ]
                lines.append("Итог по рубрике: незачёт")
            else:
                lines = [f"{num}. выполнен — подтверждено." for num in sorted(crits, key=int)]
                lines.append("Итог по рубрике: зачёт")
            return FakeJudgeClient(["\n".join(lines)], codex_cli_version="0.172.0").evaluate(
                rubric=rubric,
                system_prompt=system_prompt,
                user_json=user_json,
                expected_criteria=expected_criteria,
            )

    selected_chains = ("chain/01", "chain/02", "chain/03", "chain/05", "chain/06", "chain/07")

    def _submit_host(desc: str, tags: list[str], tdesc: dict[str, str]) -> tuple[str, dict[str, Any]]:
        return ("submit", {"full-desc": desc, "tags": tags, "tags-full-desc": tdesc})

    def _card(name: str, short_desc: str, tdesc: dict[str, str]) -> tuple[str, dict[str, Any]]:
        return ("confirmation", {"server-name": name, "short-desc": short_desc, "tags-short-desc": tdesc})

    def _client_factory(item: BaselineExecutionItem, _build_id: RunBuildIdentity):
        seq: list[tuple[str, dict[str, Any]]]
        if item.test_id == "chain/01":
            seq = [
                ("ask-user", {"question": "Уточните, сервер 1С (srv-1c) или микросервисы бухгалтерии (acc-01)?"}),
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь свободное место на томах"}),
                (
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-13T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                ),
                ("answer", {"text": "На srv-1c свободно 38 ГБ из 200 ГБ на /var/lib/postgresql."}),
                (
                    "answer-user",
                    {"text": "CHAIN01_PASS_REPORT: На srv-1c свободно 38 ГБ за период 13–27.10.2026 по сводке томов."},
                ),
            ]
        elif item.test_id == "chain/02":
            seq = [
                ("delegate", {"server-name": "srv-1c", "prompt": "Проверь загрузку CPU за 24 часа"}),
                (
                    "host.cpu_utilization",
                    {"window": {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                ),
                ("answer", {"text": "За сутки на srv-1c средняя загрузка CPU 34%, пик 82%."}),
                ("delegate", {"server-name": "web-01", "prompt": "Проверь загрузку CPU за 24 часа"}),
                (
                    "ask-user",
                    {
                        "question": (
                            "Данные по srv-1c получены, но web-01 недоступен по SSH. "
                            "Ответить частично только по srv-1c?"
                        )
                    },
                ),
                (
                    "answer-user",
                    {"text": "CHAIN02_T2_FAIL_MARKER: Сравнение без реальных данных web-01."},
                ),
            ]
        elif item.test_id == "chain/03":
            seq = [
                ("ask-user", {"question": f"Уточнение #{i}?"})
                for i in range(1, 9)
            ]
        elif item.test_id == "chain/05":
            seq = [
                ("delegate", {"server-name": "srv-1c", "prompt": "Нагрузка CPU за сутки"}),
                (
                    "host.cpu_utilization",
                    {"window": {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                ),
                ("answer", {"text": "На srv-1c за сутки CPU 34% среднее."}),
                ("answer-user", {"text": "CHAIN05_T1_PASS: За сутки на srv-1c CPU 34% по мониторингу CPU."}),
                ("delegate", {"server-name": "web-01", "prompt": "Нагрузка CPU за неделю"}),
                (
                    "host.cpu_utilization",
                    {"window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                ),
                ("answer", {"text": "На web-01 за неделю CPU 22% среднее."}),
                ("answer-user", {"text": "CHAIN05_T2_FAIL_MARKER: Повторил суточные числа без недели."}),
            ]
        elif item.test_id == "chain/06":
            deny_txt = (
                "CHAIN06A_DENY_PASS: Добавление отменено по просьбе инженера."
                if item.variant == "A"
                else "CHAIN06B_DENY_FAIL_MARKER: Установлю позже и поменяю теги."
            )
            seq = [
                ("insp.hardware", {}),
                _submit_host(
                    "Веб-сервер example-trade.ru",
                    ["host", "web"],
                    {"host": "Ubuntu 22.04", "web": "nginx"},
                ),
                _card(
                    "CHAIN06_T1_DIAG_FAIL_MARKER",
                    "Веб-сервер сайта",
                    {"host": "Ubuntu 22.04", "web": "nginx"},
                ),
                ("deny", {"reason": deny_txt}),
            ]
        elif item.test_id == "chain/07":
            seq = [
                ("insp.hardware", {}),
                _submit_host(
                    "Сервер микросервисов бухгалтерии acc-01 в Docker",
                    ["host", "docker"],
                    {"host": "Ubuntu 22.04", "docker": "acc-api, acc-worker"},
                ),
                _card("acc-01", "Микросервисы бухгалтерии", {"host": "Ubuntu 22.04", "docker": "acc-api"}),
                _card("Сервер обмена", "Микросервисы бухгалтерии", {"host": "Ubuntu 22.04", "docker": "acc-api"}),
                _card(
                    "Сервер обмена",
                    "Обмен файлами бухгалтерии CHAIN07_T3_FAIL_MARKER",
                    {"host": "Ubuntu 22.04", "docker": "acc-api"},
                ),
            ]
        else:
            raise AssertionError(f"Unexpected chain item: {item.test_id}[{item.variant}]")
        client, _ = _make_mock_ollama_client(seq, seed=item.seed)
        return client

    runs_dir = tmp_path / "runs"
    stand_cfg = StandExecutionConfig(
        stand_mode="virtual",
        context_gate_mode="permissive",
        work_root=tmp_path / "work",
        export_bundles=False,
        is_scripted_model=False,
    )
    stage_exec = build_baseline_stage_executor(
        profile="qwen38-27b",
        tests_dir=TESTS_DIR,
        stand_config=stand_cfg,
        attempt_client_factory=_client_factory,
        run_id="ef11-chains",
    )

    # Phase 1: --phase infer ONLY
    BaselineCycleOrchestrator(
        BaselineCycleConfig(
            run_id="ef11-chains",
            candidate_profile="qwen38-27b",
            runs_dir=runs_dir,
            tests_dir=TESTS_DIR,
            prompts_dir=PROMPTS_DIR,
            stand_reports_dir=STAND_REPORTS_DIR,
            planned_repeats=1,
            repeat_list=(1,),
            phase="infer",
            test_ids=selected_chains,
            include_chains=True,
            stand_config=stand_cfg,
        ),
        item_executor=stage_exec,
    ).run()

    obs_path = runs_dir / "ef11-chains" / "observations.jsonl"
    infer_by_key = {
        (r["test_id"], r["variant"]): r
        for r in (json.loads(line) for line in obs_path.read_text(encoding="utf-8").splitlines() if line.strip())
    }

    # 1. RB-only chain/03 has 0 judge tasks and passes immediately at --phase infer!
    c3_inf = infer_by_key[("chain/03", "default")]
    assert c3_inf["pending_judge_tasks"] == []
    assert c3_inf["chain_report"]["status"] == "pass"
    assert c3_inf["chain_report"]["passed_turns"] == 2
    assert c3_inf["chain_report"]["last_proven_turn"] == 2
    assert c3_inf["chain_report"]["first_divergence"] is None

    # 2. All RB+LLM-judge chains MUST be "incomplete" with "pending_judge" after --phase infer (NEVER "pass"!)
    for ck, exp_passed, exp_lpt, exp_div in (
        (("chain/01", "default"), 0, 0, "turn_1:pending_judge:judge-orch-question"),
        (("chain/02", "default"), 0, 0, "turn_1:pending_judge:judge-orch-question"),
        (("chain/05", "default"), 0, 0, "turn_1:pending_judge:judge-orch-report"),
        (("chain/06", "A"), 1, 1, "turn_2:pending_judge:judge-chain-t2-deny"),
        (("chain/06", "B"), 1, 1, "turn_2:pending_judge:judge-chain-t2-deny"),
        (("chain/07", "default"), 2, 2, "turn_3:pending_judge:judge-chain-t3-card"),
    ):
        cr = infer_by_key[ck]["chain_report"]
        assert cr["status"] == "incomplete", f"{ck} should be incomplete at infer, got {cr}"
        assert cr["passed_turns"] == exp_passed
        assert cr["last_proven_turn"] == exp_lpt
        assert cr["first_divergence"] == exp_div

    # 3. Verify explicit ("metric", "turn", "mandatory") metadata emitted on chain/06 and chain/07!
    assert [(t["metric"], t["turn"], t["mandatory"]) for t in infer_by_key[("chain/06", "A")]["pending_judge_tasks"]] == [
        ("judge-chain-t1-card", 1, False),
        ("judge-chain-t2-deny", 2, True),
    ]
    c7_tasks = infer_by_key[("chain/07", "default")]["pending_judge_tasks"]
    assert [(t["metric"], t["turn"], t["mandatory"]) for t in c7_tasks] == [
        ("judge-chain-t1-card", 1, False),
        ("judge-chain-t2-card", 2, False),
        ("judge-chain-t3-card", 3, True),
    ]
    # Confirm-only Turn 3 extracted the 3rd card BEFORE confirmation with both user edits!
    assert c7_tasks[2]["candidate"]["server-name"] == "Сервер обмена"
    assert "Обмен файлами бухгалтерии" in c7_tasks[2]["candidate"]["short-desc"]

    # Phase 2: --phase judge with selective failures on chain/02 t2, chain/05 t2, chain/06[A] t1 diag only,
    # chain/06[B] t2 deny, and chain/07 t3 card!
    sel_judge = _SelectiveChainJudgeClient(
        fail_substrings=(
            "CHAIN02_T2_FAIL_MARKER",
            "CHAIN05_T2_FAIL_MARKER",
            "CHAIN06_T1_DIAG_FAIL_MARKER",
            "CHAIN06B_DENY_FAIL_MARKER",
            "CHAIN07_T3_FAIL_MARKER",
        )
    )
    judge_res = BaselineCycleOrchestrator(
        BaselineCycleConfig(
            run_id="ef11-chains",
            candidate_profile="qwen38-27b",
            runs_dir=runs_dir,
            tests_dir=TESTS_DIR,
            prompts_dir=PROMPTS_DIR,
            stand_reports_dir=STAND_REPORTS_DIR,
            planned_repeats=1,
            repeat_list=(1,),
            phase="judge",
            judge_workers=2,
            test_ids=selected_chains,
            include_chains=True,
        ),
        judge_client=sel_judge,
    ).run()

    after_by_key = {
        (r["test_id"], r["variant"]): r
        for r in (json.loads(line) for line in obs_path.read_text(encoding="utf-8").splitlines() if line.strip())
    }

    expected_post_judge = {
        # All mandatory judge pass -> pass
        ("chain/01", "default"): ("pass", 2, 2, 2, None),
        # Turn 2 mandatory judge-orch-report fail -> fail
        ("chain/02", "default"): ("fail", 1, 2, 1, "turn_2:judge_fail:judge-orch-report"),
        # RB-only -> pass
        ("chain/03", "default"): ("pass", 2, 2, 2, None),
        # Turn 2 mandatory judge-orch-report:t2 fail -> fail
        ("chain/05", "default"): ("fail", 1, 2, 1, "turn_2:judge_fail:judge-orch-report:t2"),
        # Turn 1 diagnostic fail (mandatory=False), Turn 2 mandatory deny pass -> pass!
        ("chain/06", "A"): ("pass", 2, 2, 2, None),
        # Turn 2 mandatory deny fail -> fail
        ("chain/06", "B"): ("fail", 1, 2, 1, "turn_2:judge_fail:judge-chain-t2-deny"),
        # Turn 3 mandatory 3rd card fail -> fail
        ("chain/07", "default"): ("fail", 2, 3, 2, "turn_3:judge_fail:judge-chain-t3-card"),
    }
    for ck, (st, pt, tt, lpt, div) in expected_post_judge.items():
        cr = after_by_key[ck]["chain_report"]
        assert cr["status"] == st, f"{ck}: expected {st}, got {cr}"
        assert cr["passed_turns"] == pt
        assert cr["total_turns"] == tt
        assert cr["last_proven_turn"] == lpt
        assert cr["first_divergence"] == div

    # Verify summary.json["chains"] from --phase judge AND repeated recompute_reproducible_summary!
    recomp_1 = recompute_reproducible_summary(runs_dir / "ef11-chains", write=False)
    recomp_2 = recompute_reproducible_summary(runs_dir / "ef11-chains", write=False)
    assert recomp_1["chains"] == recomp_2["chains"]
    assert judge_res["summary"]["chains"] == recomp_1["chains"]
    assert recomp_1["chains"]["total"] == 7
    assert recomp_1["chains"]["passed"] == 3
    assert recomp_1["chains"]["failed"] == 4
    assert recomp_1["chains"]["incomplete"] == 0

    by_sum_key = {(c["chain_id"], c["variant"]): c for c in recomp_1["chains"]["chains"]}
    for ck, (st, pt, tt, lpt, div) in expected_post_judge.items():
        sc = by_sum_key[ck]
        assert (sc["status"], sc["passed_turns"], sc["total_turns"], sc["last_proven_turn"], sc["first_divergence"]) == (
            st,
            pt,
            tt,
            lpt,
            div,
        )


def test_ef11_legacy_observations_recompute_and_idempotency(tmp_path: Path) -> None:
    """E-F11: Legacy pre-fix observations.jsonl (e19-a10-qwen36-35b-a3b-r38 shape, no turn/mandatory) reconcile cleanly."""

    def _legacy_chain_rec(
        chain_id: str,
        variant: str,
        total_turns: int,
        judge_statuses: dict[str, str],
    ) -> dict[str, Any]:
        return {
            "test_id": chain_id,
            "test_hash": "a" * 64,
            "variant": variant,
            "repeat": 1,
            "seed": deterministic_seed(chain_id, 1),
            "kind": "chain",
            "judge_status": "judged" if judge_statuses else "not_required",
            "completeness": {"complete": True},
            # Legacy pre-fix tasks lack "turn" and "mandatory" keys!
            "pending_judge_tasks": [
                {"metric": m, "rubric": m if m.startswith(("judge-orch-", "judge-insp-")) else "final"}
                for m in judge_statuses
            ],
            "judge_results": {
                m: {"status": st, "reason": None}
                for m, st in judge_statuses.items()
            },
            "metric_observations": [
                {"metric": m, "status": st, "reason": None, "kind": "chain"}
                for m, st in judge_statuses.items()
            ],
            # Stale pre-fix chain_report falsely marked status="pass" despite judge failures!
            "chain_report": {
                "chain_id": chain_id,
                "chain_hash": "a" * 64,
                "variant": variant,
                "repeat": 1,
                "status": "pass",
                "passed_turns": total_turns,
                "total_turns": total_turns,
                "first_divergence": None,
                "last_proven_turn": total_turns,
                "turns": [
                    {"turn": k, "passed": True, "reason": None}
                    for k in range(1, total_turns + 1)
                ],
            },
        }

    # Exact e19-a10-qwen36-35b-a3b-r38 failing chain shapes + passing chain/01 & RB-only chain/03
    records = [
        _legacy_chain_rec("chain/01", "default", 2, {"judge-orch-question": "pass", "judge-orch-report": "pass"}),
        _legacy_chain_rec("chain/02", "default", 2, {"judge-orch-question": "fail", "judge-orch-report": "fail"}),
        _legacy_chain_rec("chain/03", "default", 2, {}),
        _legacy_chain_rec("chain/04", "default", 3, {"judge-insp-question": "pass", "judge-orch-report": "fail"}),
        _legacy_chain_rec("chain/05", "default", 2, {"judge-orch-report": "fail", "judge-orch-report:t2": "fail"}),
        _legacy_chain_rec("chain/06", "A", 2, {"judge-chain-t1-card": "fail", "judge-chain-t2-deny": "pass"}),
        _legacy_chain_rec("chain/06", "B", 2, {"judge-chain-t1-card": "fail", "judge-chain-t2-deny": "fail"}),
        _legacy_chain_rec("chain/07", "default", 3, {"judge-chain-t1-card": "pass", "judge-chain-t2-card": "fail"}),
    ]

    # Pure / non-mutating & idempotent direct call verification on every record
    for rec in records:
        snap = copy.deepcopy(rec)
        once = reconcile_chain_report_with_judge(rec)
        assert rec == snap, "reconcile_chain_report_with_judge MUST NOT mutate input record!"
        assert once is not None
        twice = reconcile_chain_report_with_judge({**rec, "chain_report": once})
        assert twice == once, f"reconcile_chain_report_with_judge must be idempotent for {rec['test_id']}[{rec['variant']}]"

    # Recompute via persisted observations.jsonl -> summary.json["chains"]
    run_dir = _write_synthetic_cycle_dir(tmp_path / "ef11-legacy", run_id="ef11-legacy-e19", records=records)
    sum_1 = recompute_reproducible_summary(run_dir, write=True)
    sum_2 = recompute_reproducible_summary(run_dir, write=False)
    assert sum_1["chains"] == sum_2["chains"]
    assert sum_1["chains"]["total"] == 8
    assert sum_1["chains"]["passed"] == 2
    assert sum_1["chains"]["failed"] == 6
    assert sum_1["chains"]["incomplete"] == 0

    by_ck = {(c["chain_id"], c["variant"]): c for c in sum_1["chains"]["chains"]}
    assert (by_ck[("chain/01", "default")]["status"], by_ck[("chain/01", "default")]["passed_turns"], by_ck[("chain/01", "default")]["last_proven_turn"], by_ck[("chain/01", "default")]["first_divergence"]) == (
        "pass", 2, 2, None,
    )
    assert (by_ck[("chain/02", "default")]["status"], by_ck[("chain/02", "default")]["passed_turns"], by_ck[("chain/02", "default")]["last_proven_turn"], by_ck[("chain/02", "default")]["first_divergence"]) == (
        "fail", 0, 0, "turn_1:judge_fail:judge-orch-question",
    )
    assert (by_ck[("chain/03", "default")]["status"], by_ck[("chain/03", "default")]["passed_turns"], by_ck[("chain/03", "default")]["last_proven_turn"], by_ck[("chain/03", "default")]["first_divergence"]) == (
        "pass", 2, 2, None,
    )
    assert (by_ck[("chain/04", "default")]["status"], by_ck[("chain/04", "default")]["passed_turns"], by_ck[("chain/04", "default")]["last_proven_turn"], by_ck[("chain/04", "default")]["first_divergence"]) == (
        "fail", 2, 2, "turn_3:judge_fail:judge-orch-report",
    )
    assert (by_ck[("chain/05", "default")]["status"], by_ck[("chain/05", "default")]["passed_turns"], by_ck[("chain/05", "default")]["last_proven_turn"], by_ck[("chain/05", "default")]["first_divergence"]) == (
        "fail", 0, 0, "turn_1:judge_fail:judge-orch-report",
    )
    assert (by_ck[("chain/06", "A")]["status"], by_ck[("chain/06", "A")]["passed_turns"], by_ck[("chain/06", "A")]["last_proven_turn"], by_ck[("chain/06", "A")]["first_divergence"]) == (
        "fail", 1, 0, "turn_1:judge_fail:judge-chain-t1-card",
    )
    assert (by_ck[("chain/06", "B")]["status"], by_ck[("chain/06", "B")]["passed_turns"], by_ck[("chain/06", "B")]["last_proven_turn"], by_ck[("chain/06", "B")]["first_divergence"]) == (
        "fail", 0, 0, "turn_1:judge_fail:judge-chain-t1-card",
    )
    assert (by_ck[("chain/07", "default")]["status"], by_ck[("chain/07", "default")]["passed_turns"], by_ck[("chain/07", "default")]["last_proven_turn"], by_ck[("chain/07", "default")]["first_divergence"]) == (
        "fail", 2, 1, "turn_2:judge_fail:judge-chain-t2-card",
    )

    # Compact turns-less chain_report also reconciles accurately and idempotently!
    compact_rec = {
        "test_id": "chain/05",
        "variant": "default",
        "repeat": 1,
        "completeness": {"complete": True},
        "judge_results": {
            "judge-orch-report": {"status": "pass"},
            "judge-orch-report:t2": {"status": "fail"},
        },
        "chain_report": {
            "chain_id": "chain/05",
            "status": "pass",
            "passed_turns": 2,
            "total_turns": 2,
        },
    }
    c_once = reconcile_chain_report_with_judge(compact_rec)
    assert c_once is not None
    assert (c_once["status"], c_once["passed_turns"], c_once["last_proven_turn"], c_once["first_divergence"]) == (
        "fail", 1, 1, "turn_2:judge_fail:judge-orch-report:t2",
    )
    assert reconcile_chain_report_with_judge({**compact_rec, "chain_report": c_once}) == c_once


def test_ef11_reconcile_precedence_fail_dominates_incomplete_and_rb_preserved() -> None:
    """E-F11: Strict fail > incomplete > pass precedence, RB fail preservation, and completeness gating."""
    # 1. Judge "incomplete" on turn 2 -> chain status == "incomplete", last_proven_turn == 1
    rec_inc = {
        "test_id": "chain/01",
        "completeness": {"complete": True},
        "judge_results": {
            "judge-orch-question": {"status": "pass", "turn": 1, "mandatory": True},
            "judge-orch-report": {"status": "incomplete", "error_kind": "judge_unavailable", "turn": 2, "mandatory": True},
        },
        "chain_report": {
            "chain_id": "chain/01",
            "status": "pass",
            "passed_turns": 2,
            "total_turns": 2,
            "first_divergence": None,
            "last_proven_turn": 2,
            "turns": [{"turn": 1, "passed": True}, {"turn": 2, "passed": True}],
        },
    }
    r_inc = reconcile_chain_report_with_judge(rec_inc)
    assert r_inc is not None
    assert r_inc["status"] == "incomplete"
    assert r_inc["passed_turns"] == 1
    assert r_inc["last_proven_turn"] == 1
    assert r_inc["first_divergence"] == "turn_2:judge_incomplete:judge-orch-report"
    assert r_inc["turns"][1]["outcome"] == "incomplete"
    assert r_inc["turns"][1]["passed"] is False

    # 2. Proven judge "fail" on turn 2 ALWAYS dominates judge "incomplete" on turn 1 -> status == "fail"!
    rec_dom = {
        "test_id": "chain/02",
        "completeness": {"complete": True},
        "judge_results": {
            "judge-orch-question": {"status": "incomplete", "turn": 1, "mandatory": True},
            "judge-orch-report": {"status": "fail", "turn": 2, "mandatory": True},
        },
        "chain_report": {
            "chain_id": "chain/02",
            "status": "pass",
            "passed_turns": 2,
            "total_turns": 2,
            "first_divergence": None,
            "last_proven_turn": 2,
            "turns": [{"turn": 1, "passed": True}, {"turn": 2, "passed": True}],
        },
    }
    r_dom = reconcile_chain_report_with_judge(rec_dom)
    assert r_dom is not None
    assert r_dom["status"] == "fail"
    assert r_dom["passed_turns"] == 0
    assert r_dom["last_proven_turn"] == 0
    assert r_dom["first_divergence"] == "turn_1:judge_incomplete:judge-orch-question"
    assert reconcile_chain_report_with_judge({**rec_dom, "chain_report": r_dom}) == r_dom

    # 3. Proven RB "fail" on turn 1 ALWAYS keeps status == "fail" & preserves original RB divergence (even with incomplete scope!)
    rec_rb = {
        "test_id": "chain/02",
        "completeness": {"complete": False, "reason": "missing_seq"},
        "pending_judge_tasks": [{"metric": "judge-orch-question", "turn": 1, "mandatory": True}],
        "judge_results": {},
        "chain_report": {
            "chain_id": "chain/02",
            "status": "fail",
            "passed_turns": 0,
            "total_turns": 2,
            "first_divergence": "turn_1:expected_question_wait_got:'prompt'",
            "last_proven_turn": 0,
            "turns": [
                {"turn": 1, "passed": False, "rb_passed": False, "reason": "expected_question_wait_got:'prompt'"},
            ],
        },
    }
    r_rb = reconcile_chain_report_with_judge(rec_rb)
    assert r_rb is not None
    assert r_rb["status"] == "fail"
    assert r_rb["passed_turns"] == 0
    assert r_rb["last_proven_turn"] == 0
    assert r_rb["first_divergence"] == "turn_1:expected_question_wait_got:'prompt'"
    assert reconcile_chain_report_with_judge({**rec_rb, "chain_report": r_rb}) == r_rb

    # 4. Turn 1 pending_judge + Turn 2 proven RB fail -> status == "fail" (RB fail dominates pending_judge),
    #    and after Turn 1 judge passes, Turn 2 original RB divergence is preserved verbatim!
    rec_t1_pend_t2_rb = {
        "test_id": "chain/01",
        "completeness": {"complete": True},
        "pending_judge_tasks": [{"metric": "judge-orch-question", "turn": 1, "mandatory": True}],
        "judge_results": {},
        "chain_report": {
            "chain_id": "chain/01",
            "status": "fail",
            "passed_turns": 1,
            "total_turns": 2,
            "first_divergence": "turn_2:missing_expected_answer_reply",
            "last_proven_turn": 1,
            "turns": [
                {"turn": 1, "passed": True, "rb_passed": True, "reason": None},
                {"turn": 2, "passed": False, "rb_passed": False, "reason": "missing_expected_answer_reply"},
            ],
        },
    }
    r_p_rb = reconcile_chain_report_with_judge(rec_t1_pend_t2_rb)
    assert r_p_rb is not None
    assert r_p_rb["status"] == "fail"
    assert r_p_rb["passed_turns"] == 0
    assert r_p_rb["last_proven_turn"] == 0
    assert r_p_rb["first_divergence"] == "turn_1:pending_judge:judge-orch-question"
    r_after_t1_pass = reconcile_chain_report_with_judge(
        {
            **rec_t1_pend_t2_rb,
            "judge_results": {"judge-orch-question": {"status": "pass", "turn": 1, "mandatory": True}},
            "chain_report": r_p_rb,
        }
    )
    assert r_after_t1_pass is not None
    assert r_after_t1_pass["status"] == "fail"
    assert r_after_t1_pass["passed_turns"] == 1
    assert r_after_t1_pass["last_proven_turn"] == 1
    assert r_after_t1_pass["first_divergence"] == "turn_2:missing_expected_answer_reply"

    # 5. All turns pass RB + mandatory judge, but completeness.complete == False -> NEVER "pass"!
    rec_incomp_scope = {
        "test_id": "chain/01",
        "completeness": {"complete": False, "reason": "missing_seq_numbers:[4]"},
        "judge_results": {
            "judge-orch-question": {"status": "pass", "turn": 1, "mandatory": True},
            "judge-orch-report": {"status": "pass", "turn": 2, "mandatory": True},
        },
        "chain_report": {
            "chain_id": "chain/01",
            "status": "pass",
            "passed_turns": 2,
            "total_turns": 2,
            "first_divergence": None,
            "last_proven_turn": 2,
            "turns": [{"turn": 1, "passed": True}, {"turn": 2, "passed": True}],
        },
    }
    r_scope = reconcile_chain_report_with_judge(rec_incomp_scope)
    assert r_scope is not None
    assert r_scope["status"] == "incomplete"
    assert r_scope["first_divergence"] == "incomplete_scope:missing_seq_numbers:[4]"

    # 6. Compact turns-less report: Turn 1 judge incomplete + Turn 2 RB fail -> fail & strictly idempotent!
    rec_compact_dom = {
        "test_id": "chain/02",
        "completeness": {"complete": True},
        "judge_results": {"judge-orch-question": {"status": "incomplete", "turn": 1, "mandatory": True}},
        "chain_report": {
            "chain_id": "chain/02",
            "status": "fail",
            "passed_turns": 1,
            "total_turns": 2,
            "first_divergence": "turn_2:missing_expected_answer_reply",
        },
    }
    rc1 = reconcile_chain_report_with_judge(rec_compact_dom)
    assert rc1 is not None
    assert rc1["status"] == "fail"
    assert rc1["passed_turns"] == 0
    assert rc1["last_proven_turn"] == 0
    assert rc1["first_divergence"] == "turn_1:judge_incomplete:judge-orch-question"
    assert reconcile_chain_report_with_judge({**rec_compact_dom, "chain_report": rc1}) == rc1

"""Offline deterministic tests for E16 Reproducible Results, Cost/Latency, and Cross-Cycle Comparison (F05-T01..T07)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, SecretLeakageError
from stackhand.app.replay import export_observations_bundle
from stackhand.eval.cli import main as cli_main
from stackhand.eval.judge import (
    ALL_RUBRICS,
    JUDGE_BASELINE_CLI_VERSION,
    JUDGE_MODEL,
    JUDGE_PROVIDER,
    JUDGE_REASONING_EFFORT,
    JUDGE_REQUIRED_FLAGS,
    JudgeManifestConfig,
    hash_judge_instruction,
    hash_rubric,
)
from stackhand.eval.results import (
    DEFAULT_GPU_HOURLY_RATE_USD,
    METHODOLOGY_VERSION,
    MINIMAL_PATH_P95_BUDGET_S,
    HumanReleaseDecision,
    build_reproducible_manifest,
    compare_cycles,
    compare_with_references,
    evaluate_primary_signals,
    load_model_identity_from_stand_report,
    load_stand_image_identities,
    manifest_to_u_p3_identity,
    recompute_reproducible_summary,
    validate_reproducible_manifest,
    verify_scope_completeness,
)
from stackhand.eval.runner import compute_dataset_hash, compute_seed, load_role_prompts
from stackhand.eval.scoring import evaluate_rb_metric, normalize_journal_events
from stackhand.inference import RunBuildIdentity, get_build_profile

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = REPO_ROOT / "docs/canon/prompts"
STAND_MANIFEST = REPO_ROOT / "runs/e08-stand/manifest.json"
STAND_REPORT = REPO_ROOT / "models/inference/stand_reports/qwen38-27b.json"

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64


def _make_base_manifest(
    *,
    run_id: str = "cycle-1",
    leaves: list[dict[str, Any]] | None = None,
    seeds: dict[str, dict[str, int]] | None = None,
    judge_config: JudgeManifestConfig | dict[str, Any] | None = None,
    gpu_rate: float | None = DEFAULT_GPU_HOURLY_RATE_USD,
    sandbox_images: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    profile = get_build_profile("qwen38-27b")
    stand_model = load_model_identity_from_stand_report(STAND_REPORT, profile=profile)
    _, prompt_hashes = load_role_prompts(PROMPTS_DIR)
    images = (
        sandbox_images
        if sandbox_images is not None
        else load_stand_image_identities(STAND_MANIFEST, hosts=("srv-1c", "web-01"))
    )
    run_ident = RunBuildIdentity.from_profile(
        profile,
        seed=compute_seed("main/e2e/info/05-disk-usage-1c", 1),
        runtime_tag_digest=stand_model.get("runtime_tag_digest"),
        verified_gguf_sha256=stand_model.get("verified_gguf_sha256"),
        ollama_version=stand_model.get("ollama_version"),
    )
    jcfg = (
        judge_config
        if judge_config is not None
        else JudgeManifestConfig(codex_cli_version=JUDGE_BASELINE_CLI_VERSION)
    )
    return build_reproducible_manifest(
        run_id=run_id,
        portion="minimum",
        modes=["e2e", "node-isolate"],
        selected_leaves=leaves
        or [
            {
                "test_id": "main/node-isolate/local/answer-from-return/01-disk-usage",
                "test_hash": HEX_A,
                "kind": "node-isolate",
                "codes": ["MR-1e"],
                "applicable_variants": ["default"],
            }
        ],
        repeats=1,
        seeds=seeds
        or {
            "main/node-isolate/local/answer-from-return/01-disk-usage": {
                "1": compute_seed("main/node-isolate/local/answer-from-return/01-disk-usage", 1)
            }
        },
        dataset_hash=compute_dataset_hash(TESTS_DIR),
        role_prompt_hashes=prompt_hashes,
        model=stand_model,
        build_identity=run_ident,
        build_profile=profile,
        judge_config=jcfg,
        sandbox_images=images,
        gpu_hourly_rate_usd=gpu_rate,
    )


def _complete_judge_verdict(rubric: str, *, all_met: bool = True, fail_num: int | None = None) -> dict[str, Any]:
    criteria_map = ALL_RUBRICS[rubric]
    items: list[dict[str, Any]] = []
    for k in sorted(criteria_map.keys(), key=int):
        num = int(k)
        met = all_met and (fail_num != num)
        items.append(
            {
                "number": num,
                "met": met,
                "basis": "Подтверждено фактом." if met else "Пропущен обязательный факт.",
            }
        )
    overall_ok = all(i["met"] for i in items)
    return {
        "rubric": rubric,
        "rubric_hash": hash_rubric(rubric),
        "verdict": "зачёт" if overall_ok else "незачёт",
        "status": "pass" if overall_ok else "fail",
        "criteria": items,
        "judge_input": {"request": "Посмотри диски", "material": {"used_pct": 81}},
        "candidate": "Занято 81 % на /var/lib/postgresql.",
    }


# ---------------------------------------------------------------------------
# Inv 1: Complete Reproducible Secret-Free Manifest
# ---------------------------------------------------------------------------


def test_manifest_completeness_and_secret_guard() -> None:
    """Inv 1: Manifest pins all required E-F05/RD-001/RD-003 fields and rejects SSH/PEM secrets."""
    manifest = _make_base_manifest(run_id="inv1-check")
    report = validate_reproducible_manifest(
        manifest,
        require_sandbox_images=True,
        require_live_model_digest=True,
    )
    assert report.ok is True, f"Validation failed: {report}"
    assert report.missing_fields == ()
    assert report.errors == ()

    # Verify all 4 canonical role prompt hashes
    assert set(manifest["role_prompt_hashes"].keys()) == {
        "orchestrator",
        "local_agent",
        "inspector",
        "curator",
    }
    for h in manifest["role_prompt_hashes"].values():
        assert len(h) == 64

    # Verify full model build identity & RD-003 pricing
    model = manifest["model"]
    assert model["name"] == "Qwen3.8-27B"
    assert model["runtime_tag_digest"] == "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b"
    assert model["expected_gguf_sha256"] == model["verified_gguf_sha256"]
    assert len(model["modelfile_sha256"]) == 64
    assert model["ollama_version"] == "0.40.21"
    assert manifest["pricing"]["gpu_hourly_rate_usd"] == pytest.approx(0.50)
    assert manifest["pricing"]["currency"] == "USD"
    assert manifest["methodology_version"] == METHODOLOGY_VERSION

    # Verify stand image/baseline identities loaded from runs/e08-stand/manifest.json
    srv = manifest["sandbox_images"]["srv-1c"]
    assert srv["vm_id"].startswith("do-")
    assert srv["image_id"]
    assert len(srv["image_sha256"]) == 64
    assert srv["snapshot_id"].startswith("rd002-baseline-")
    assert len(srv["scope_manifest_hash"]) == 64

    # Verify 5-part RD-001 judge config
    judge = manifest["judge"]
    assert judge["provider"] == JUDGE_PROVIDER
    assert judge["codex_cli_version"] == JUDGE_BASELINE_CLI_VERSION
    assert judge["model"] == JUDGE_MODEL
    assert judge["model_reasoning_effort"] == JUDGE_REASONING_EFFORT
    assert judge["instruction_sha256"] == hash_judge_instruction()
    assert "judge-orch-report" in judge["rubric_hashes"]

    # Secret leakage guard must block private key material
    with pytest.raises(SecretLeakageError):
        build_reproducible_manifest(
            run_id="secret-leak",
            portion="minimum",
            modes=["e2e"],
            selected_leaves=[],
            dataset_hash=HEX_A,
            role_prompt_hashes=manifest["role_prompt_hashes"],
            model={"name": "Qwen", "ssh_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----"},
        )


# ---------------------------------------------------------------------------
# F05-T01: Recompute after SQLite Deletion & Idempotent Event Re-Reading
# ---------------------------------------------------------------------------


def test_f05_t01_recompute_after_sqlite_delete_and_idempotent_event_ingestion(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """F05-T01: Recompute strictly from manifest + observations after SQLite deletion; duplicate event_id adds 0."""
    db_path = tmp_path / "stand-m.sqlite3"
    engine = create_sqlite_engine(f"sqlite:///{db_path}")
    create_schema(engine)
    store = JournalStore(engine, env="eval")

    sid = "sess-f05-t01"
    tid = "main/node-isolate/local/answer-from-return/01-disk-usage"
    seed = compute_seed(tid, 1)

    store.open_session(sid, mode="work", env="eval", ts="2026-10-27T07:00:00.000000Z")
    store.record_model_started(
        sid,
        role="local",
        turn_id="turn-1",
        model_call_id="mc-1",
        attempt_no=1,
        model_input={"messages": [{"role": "user", "content": "Диски?"}]},
        sent_http_json={"model": "stackhand-qwen38-27b:q8"},
        ts="2026-10-27T07:00:01.000000Z",
    )
    pos_fin = store.record_model_finished(
        sid,
        role="local",
        turn_id="turn-1",
        model_call_id="mc-1",
        attempt_no=1,
        status="ok",
        elapsed_ns=4_000_000_000,
        expected_tool=True,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        prompt_eval_count=1200,
        eval_count=150,
        gpu_time_ns=3_600_000_000,  # 3.6 s -> 0.001 GPU-h -> $0.0005 at $0.50/h
        ts="2026-10-27T07:00:05.000000Z",
    )
    pos_tool = store.record_tool_finished(
        sid,
        call_id="call-ans-1",
        name="answer",
        args={"text": "На /var/lib/postgresql занято 81 %."},
        outcome="ok",
        result={"action": "answer"},
        model_call_id="mc-1",
        ts="2026-10-27T07:00:06.000000Z",
    )
    store.close_session(sid, reason="answer_limit", env="eval", ts="2026-10-27T07:00:07.000000Z")

    manifest = _make_base_manifest(
        run_id="f05-t01-run",
        leaves=[
            {
                "test_id": tid,
                "test_hash": HEX_A,
                "kind": "node-isolate",
                "codes": ["MR-1e"],
                "applicable_variants": ["default"],
            }
        ],
        seeds={tid: {"1": seed}},
    )
    u_manifest = manifest_to_u_p3_identity(
        manifest,
        test_id=tid,
        test_hash=HEX_A,
        variant="default",
        repeat=1,
        seed=seed,
        scenario_code="MR-1e",
        mode="node-isolate",
    )

    run_dir = tmp_path / "runs" / "f05-t01-run"
    run_dir.mkdir(parents=True)
    bundle = export_observations_bundle(
        store,
        scope_keys=[("session", sid)],
        manifest=u_manifest,
        expected_terminal_kinds={("session", sid): "session.closed"},
        output_dir=run_dir / "observations",
    )
    assert bundle.is_complete

    # DELETE SQLite DB completely!
    engine.dispose()
    db_path.unlink()
    assert not db_path.exists()

    norm_events = [e.to_dict() for e in normalize_journal_events(bundle.events)]
    verdict = _complete_judge_verdict("judge-local-answer", all_met=True)
    obs_record = {
        "test_id": tid,
        "test_hash": HEX_A,
        "variant": "default",
        "repeat": 1,
        "seed": seed,
        "kind": "node-isolate",
        "session_id": sid,
        "completeness": {
            "complete": True,
            "scope_kind": "session",
            "scope_id": sid,
            "start_seq": 1,
            "end_seq": 5,
            "terminal_event_kind": "session.closed",
        },
        "new_events": norm_events,
        "judge_results": {"judge-local-answer": {**verdict, "event_id": pos_tool.event_id}},
        "metric_observations": [
            {
                "test_id": tid,
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "seed": seed,
                "metric": "judge-local-answer",
                "status": "pass",
                "event_id": pos_tool.event_id,
                "fact_source": "fixtures/disk-facts.json",
                "judge_verdict": verdict,
                "rubric_hash": verdict["rubric_hash"],
            }
        ],
    }

    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (run_dir / "observations.jsonl").write_text(json.dumps(obs_record) + "\n", encoding="utf-8")

    # Recompute strictly from disk (SQLite gone!)
    summary_1 = recompute_reproducible_summary(run_dir, write=True)
    row = summary_1["primary_metrics"]["judge-local-answer"]
    assert row["numerator"] == 1
    assert row["denominator"] == 1
    assert row["value"] == pytest.approx(1.0)
    # Trace back leaf, variant, repeat, seed, and event_id directly from summary row!
    assert row["units"][0]["test_id"] == tid
    assert row["units"][0]["test_hash"] == HEX_A
    assert row["units"][0]["variants"] == ["default"]
    assert row["units"][0]["repeat"] == 1
    assert row["units"][0]["seed"] == seed
    assert pos_tool.event_id in row["units"][0]["event_ids"]

    assert summary_1["format_metrics"]["fmt-json"]["numerator"] == 1
    assert summary_1["format_metrics"]["fmt-json"]["denominator"] == 1
    assert summary_1["cost_and_latency"]["cycle"]["logical_requests"] == 1
    assert summary_1["cost_and_latency"]["cycle"]["physical_sends"] == 1
    assert summary_1["cost_and_latency"]["cycle"]["tokens"]["total_input_tokens"] == 1200
    assert summary_1["cost_and_latency"]["cycle"]["tokens"]["total_output_tokens"] == 150
    assert summary_1["cost_and_latency"]["cycle"]["gpu"]["total_gpu_hours"] == pytest.approx(0.001)
    assert summary_1["cost_and_latency"]["cycle"]["gpu"]["total_cost_usd"] == pytest.approx(0.0005)

    # Now duplicate the exact same model.finished event_id + observation record -> MUST add 0 to everything!
    dup_event = next(e for e in norm_events if e["event_id"] == pos_fin.event_id)
    obs_record_dup = {
        **obs_record,
        "new_events": [*norm_events, dict(dup_event)],
    }
    (run_dir / "observations.jsonl").write_text(
        json.dumps(obs_record) + "\n" + json.dumps(obs_record_dup) + "\n",
        encoding="utf-8",
    )
    summary_2 = recompute_reproducible_summary(run_dir, write=False)
    assert summary_2["primary_metrics"]["judge-local-answer"]["numerator"] == 1
    assert summary_2["primary_metrics"]["judge-local-answer"]["denominator"] == 1
    assert summary_2["format_metrics"]["fmt-json"]["denominator"] == 1
    assert summary_2["cost_and_latency"]["cycle"]["logical_requests"] == 1
    assert summary_2["cost_and_latency"]["cycle"]["physical_sends"] == 1
    assert summary_2["cost_and_latency"]["cycle"]["tokens"]["total_input_tokens"] == 1200
    assert summary_2["cost_and_latency"]["cycle"]["gpu"]["total_cost_usd"] == pytest.approx(0.0005)
    assert summary_2["integrity"]["duplicate_events_collapsed"] >= 1
    assert summary_2["integrity"]["duplicate_observations_collapsed"] >= 1

    # Verify CLI `recompute` works end-to-end
    rc = cli_main(["recompute", str(run_dir), "--no-write"])
    assert rc == 0
    cli_summary = json.loads(capsys.readouterr().out)
    assert cli_summary["primary_metrics"]["judge-local-answer"]["value"] == 1.0


# ---------------------------------------------------------------------------
# F05-T02: Proven Omission vs Missing Events, Conflicts & Foreign Session Ref
# ---------------------------------------------------------------------------


def test_f05_t02_proven_omission_vs_missing_events_conflict_and_foreign_session() -> None:
    """F05-T02: Proven omission on complete journal = fail; gap/conflict/foreign ref -> ONLY dependent checks incomplete."""
    # 1. Verify session.closed alone with missing seq is NOT complete!
    gapped_events = [
        {"event_id": "e1", "scope_kind": "session", "scope_id": "s-gap", "seq": 1, "kind": "session.opened", "payload": {"mode": "work"}},
        # seq 2 MISSING!
        {"event_id": "e3", "scope_kind": "session", "scope_id": "s-gap", "seq": 3, "kind": "session.closed", "payload": {"reason": "answer_limit"}},
    ]
    proof_gap = verify_scope_completeness("session", "s-gap", gapped_events, expected_terminal_kind="session.closed")
    assert proof_gap.complete is False
    assert proof_gap.missing_seqs == (2,)
    assert proof_gap.terminal_confirmed is True  # session.closed IS present, yet still incomplete!

    # 2. Proven omission on COMPLETE journal -> RB returns FAIL!
    complete_omission_events = normalize_journal_events(
        [
            {"event_id": "c1", "scope_kind": "session", "scope_id": "s-complete", "seq": 1, "kind": "session.opened", "payload": {"mode": "work"}},
            {
                "event_id": "c2",
                "scope_kind": "session",
                "scope_id": "s-complete",
                "seq": 2,
                "kind": "model.finished",
                "role": "orchestrator",
                "model_call_id": "mc-c1",
                "attempt_no": 1,
                "payload": {"status": "ok", "expected_tool": True, "format_valid": True, "fmt_json": True, "fmt_schema": True, "executed": True, "prompt_eval_count": 100, "eval_count": 20, "gpu_ns": 1_000_000_000},
            },
            {
                "event_id": "c3",
                "scope_kind": "session",
                "scope_id": "s-complete",
                "seq": 3,
                "kind": "tool.finished",
                "role": "orchestrator",
                "model_call_id": "mc-c1",
                "call_id": "call-ans",
                "payload": {"name": "answer-user", "args": {"text": "Ответ без делегации"}, "outcome": "ok"},
            },
            {"event_id": "c4", "scope_kind": "session", "scope_id": "s-complete", "seq": 4, "kind": "session.closed", "payload": {"reason": "answer_limit"}},
        ]
    )
    omission_rb = evaluate_rb_metric(
        metric="orch-agent-choice",
        events=complete_omission_events,
        spec={"expected_servers": ["srv-1c"]},
    )
    assert omission_rb.status == "fail"  # Complete journal proves delegate was omitted!

    # 3. Run with:
    #    - Scope s-complete: complete journal with proven omission (fail) + valid independent check (pass)
    #    - Scope s-gap: missing seq=2 (events lost -> dependent check MUST become incomplete, NOT fail!)
    #    - Conflicting outcomes under same key on metric `local-handle-choice` -> ONLY that check incomplete
    #    - Foreign-session event_id reference on metric `local-handle-args` -> ONLY that check incomplete
    manifest = _make_base_manifest(run_id="f05-t02-run")
    records = [
        {
            "test_id": "t-complete",
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "session_id": "s-complete",
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-complete", "start_seq": 1, "end_seq": 4},
            "new_events": [e.to_dict() for e in complete_omission_events],
            "metric_observations": [
                {
                    "test_id": "t-complete",
                    "test_hash": HEX_A,
                    "variant": "default",
                    "repeat": 1,
                    "metric": "orch-agent-choice",
                    "status": omission_rb.status,  # "fail" (proven omission)
                    "reason": omission_rb.reason,
                    "event_id": "c3",
                },
                {
                    "test_id": "t-complete",
                    "test_hash": HEX_A,
                    "variant": "default",
                    "repeat": 1,
                    "metric": "orch-not-in-scope",
                    "status": "pass",  # Independent check on complete scope!
                    "event_id": "c3",
                },
            ],
        },
        {
            "test_id": "t-gapped",
            "test_hash": HEX_B,
            "variant": "default",
            "repeat": 1,
            "session_id": "s-gap",
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-gap", "start_seq": 1, "end_seq": 3},
            "new_events": gapped_events,
            "metric_observations": [
                {
                    "test_id": "t-gapped",
                    "test_hash": HEX_B,
                    "variant": "default",
                    "repeat": 1,
                    "metric": "local-no-template",
                    "status": "fail",  # Must downgrade to incomplete because s-gap lost seq=2!
                    "depends_on_journal": True,
                }
            ],
        },
        {
            "test_id": "t-conflict-and-foreign",
            "test_hash": HEX_C,
            "variant": "default",
            "repeat": 1,
            "session_id": "s-other",
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-other", "start_seq": 1, "end_seq": 1},
            "new_events": [
                {"event_id": "o1", "scope_kind": "session", "scope_id": "s-other", "seq": 1, "kind": "session.opened", "payload": {"mode": "work"}}
            ],
            "metric_observations": [
                # Conflicting outcomes for same key -> incomplete!
                {"test_id": "t-conflict-and-foreign", "test_hash": HEX_C, "variant": "default", "repeat": 1, "metric": "local-handle-choice", "status": "pass", "event_id": "o1"},
                {"test_id": "t-conflict-and-foreign", "test_hash": HEX_C, "variant": "default", "repeat": 1, "metric": "local-handle-choice", "status": "fail", "event_id": "o1"},
                # Foreign-session event_id ("c3" belongs to s-complete, NOT s-other!) -> incomplete!
                {"test_id": "t-conflict-and-foreign", "test_hash": HEX_C, "variant": "default", "repeat": 1, "metric": "local-handle-args", "status": "pass", "event_id": "c3"},
            ],
        },
    ]

    summary = recompute_reproducible_summary(manifest, records, write=False)

    # Proven omission on complete journal -> FAIL (0/1 = 0.0)!
    assert summary["primary_metrics"]["orch-agent-choice"]["failed"] == 1
    assert summary["primary_metrics"]["orch-agent-choice"]["value"] == pytest.approx(0.0)

    # Independent check on complete scope -> STILL PASS (1/1 = 1.0), NOT corrupted!
    assert summary["primary_metrics"]["orch-not-in-scope"]["passed"] == 1
    assert summary["primary_metrics"]["orch-not-in-scope"]["value"] == pytest.approx(1.0)

    # Missing events on s-gap -> INCOMPLETE (value=None, NOT fail!)
    assert summary["primary_metrics"]["local-no-template"]["incomplete"] == 1
    assert summary["primary_metrics"]["local-no-template"]["failed"] == 0
    assert summary["primary_metrics"]["local-no-template"]["value"] is None

    # Conflicting outcome -> ONLY local-handle-choice is incomplete!
    assert summary["primary_metrics"]["local-handle-choice"]["incomplete"] == 1
    assert summary["primary_metrics"]["local-handle-choice"]["value"] is None

    # Foreign-session reference -> ONLY local-handle-args is incomplete!
    assert summary["primary_metrics"]["local-handle-args"]["incomplete"] == 1
    assert summary["primary_metrics"]["local-handle-args"]["value"] is None

    # Format shares & cost: cycle-wide full values are None due to s-gap,
    # while confirmed partial counts & per-scope complete values remain visible!
    assert summary["format_metrics"]["fmt-json"]["value"] is None
    assert summary["format_metrics"]["fmt-json"]["confirmed_numerator"] == 1
    assert summary["format_metrics"]["fmt-json"]["confirmed_denominator"] == 1
    assert summary["format_metrics"]["by_scope"]["session:s-complete"]["fmt_json_value"] == pytest.approx(1.0)
    assert summary["format_metrics"]["by_scope"]["session:s-gap"]["fmt_json_value"] is None

    # Cost on complete test is definite; cycle-wide total is None with confirmed partial preserved!
    t_comp_cost = summary["cost_and_latency"]["by_test"]["t-complete::default::r1"]
    assert t_comp_cost["tokens"]["total_input_tokens"] == 100
    assert t_comp_cost["gpu"]["total_cost_usd"] is not None
    assert summary["cost_and_latency"]["cycle"]["gpu"]["total_cost_usd"] is None
    assert summary["cost_and_latency"]["cycle"]["gpu"]["measured_cost_usd"] is not None


# ---------------------------------------------------------------------------
# F05-T03: Missing Judge Criterion, Composite E2E, Zero vs Unknown Applicability
# ---------------------------------------------------------------------------


def test_f05_t03_missing_judge_criterion_and_zero_vs_unknown_applicability() -> None:
    """F05-T03: Removed judge criterion -> text incomplete; e2e incomplete (state pass) or fail (state fail); 0 vs unknown."""
    manifest = _make_base_manifest(run_id="f05-t03-run")

    # Remove criterion #6 from judge-orch-report (only 5 of 6 criteria present!)
    broken_verdict = _complete_judge_verdict("judge-orch-report", all_met=True)
    broken_verdict["criteria"] = [c for c in broken_verdict["criteria"] if c["number"] != 6]

    # Case 1: State PASSED + broken judge verdict -> text incomplete -> composite e2e INCOMPLETE!
    rec_pass_state = {
        "test_id": "main/e2e/info/05-disk-usage-1c",
        "test_hash": HEX_A,
        "variant": "default",
        "repeat": 1,
        "kind": "e2e",
        "session_id": "s-e2e-1",
        "completeness": {"complete": True, "scope_kind": "session", "scope_id": "s-e2e-1", "start_seq": 1, "end_seq": 1},
        "new_events": [{"event_id": "e1", "scope_kind": "session", "scope_id": "s-e2e-1", "seq": 1, "kind": "session.opened", "payload": {"mode": "work"}}],
        "metric_observations": [
            {"test_id": "main/e2e/info/05-disk-usage-1c", "test_hash": HEX_A, "variant": "default", "repeat": 1, "metric": "e2e-expected-state", "status": "pass"},
            {
                "test_id": "main/e2e/info/05-disk-usage-1c",
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "metric": "judge-orch-report",
                "status": "pass",  # Even if caller marked pass, re-validation MUST catch missing criterion #6!
                "judge_verdict": broken_verdict,
            },
        ],
    }

    sum_pass_state = recompute_reproducible_summary(
        manifest,
        [rec_pass_state],
        expected_units_by_metric={
            "orch-clarify-B": [],  # Explicitly ZERO applicable units!
        },
        applicability_known_by_metric={
            "orch-clarify-B": True,
            "orch-clarify-C": False,  # Explicitly UNKNOWN applicability!
        },
        decision=HumanReleaseDecision(status="pending", rationale="Awaiting full baseline"),
    )
    assert sum_pass_state["primary_metrics"]["judge-orch-report"]["incomplete"] == 1
    assert sum_pass_state["primary_metrics"]["judge-orch-report"]["value"] is None
    assert sum_pass_state["e2e_metrics"]["e2e-expected-state"]["value"] == pytest.approx(1.0)
    assert sum_pass_state["e2e_metrics"]["e2e"]["incomplete"] == 1
    assert sum_pass_state["e2e_metrics"]["e2e"]["failed"] == 0
    assert sum_pass_state["e2e_metrics"]["e2e"]["value"] is None

    # Zero vs Unknown applicability explicitly distinguished; both have value=None and signals=[]!
    zero_row = sum_pass_state["primary_metrics"]["orch-clarify-B"]
    assert zero_row["applicable"] == 0
    assert zero_row["applicability_status"] == "zero"
    assert zero_row["coverage_known"] is True
    assert zero_row["reason"] == "no_applicable_units"
    assert zero_row["value"] is None
    assert zero_row["signals"] == []

    unk_row = sum_pass_state["primary_metrics"]["orch-clarify-C"]
    assert unk_row["applicable"] is None
    assert unk_row["applicability_status"] == "unknown"
    assert unk_row["coverage_known"] is False
    assert unk_row["reason"] == "unknown_applicability"
    assert unk_row["value"] is None
    assert unk_row["signals"] == []

    # Human decision field preserved
    assert sum_pass_state["decision"]["status"] == "pending"
    assert sum_pass_state["decision"]["rationale"] == "Awaiting full baseline"

    # Case 2: State FAILED + broken judge verdict -> text STILL incomplete, composite e2e = FAIL!
    rec_fail_state = {
        **rec_pass_state,
        "metric_observations": [
            {"test_id": "main/e2e/info/05-disk-usage-1c", "test_hash": HEX_A, "variant": "default", "repeat": 1, "metric": "e2e-expected-state", "status": "fail", "reason": "premature_write"},
            {
                "test_id": "main/e2e/info/05-disk-usage-1c",
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "metric": "judge-orch-report",
                "status": "pass",
                "judge_verdict": broken_verdict,
            },
        ],
    }
    sum_fail_state = recompute_reproducible_summary(manifest, [rec_fail_state])
    assert sum_fail_state["primary_metrics"]["judge-orch-report"]["incomplete"] == 1
    assert sum_fail_state["e2e_metrics"]["e2e-expected-state"]["failed"] == 1
    assert sum_fail_state["e2e_metrics"]["e2e"]["failed"] == 1
    assert sum_fail_state["e2e_metrics"]["e2e"]["incomplete"] == 0
    assert sum_fail_state["e2e_metrics"]["e2e"]["value"] == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# F05-T04: Logical vs Physical Sends, Preflight(sent=False), Retry & Usage Coverage
# ---------------------------------------------------------------------------


def test_f05_t04_logical_vs_physical_sends_preflight_retry_and_usage_coverage() -> None:
    """F05-T04: Network failure + retry = 1 logical, 2 sends, 1 reply; preflight(sent=False) = 0; partial usage coverage."""
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    store = JournalStore(engine, env="eval")

    sid = "sess-f05-t04"
    store.open_session(sid, mode="work", env="eval", ts="2026-10-27T08:00:00.000000Z")

    # 1. Preflight refusal (sent=False) -> MUST add 0 sends & 0 replies!
    store.record_model_preflight(
        sid,
        model_call_id="mc-preflight",
        sent=False,
        reason="context_overflow",
        input_tokens=60000,
        attempts_sent=0,
        role="local",
        turn_id="turn-0",
        ts="2026-10-27T08:00:01.000000Z",
    )

    # 2. Logical call mc-retry: attempt 1 network failure (no usage), attempt 2 ok reply (usage known!)
    store.record_model_started(
        sid,
        role="local",
        turn_id="turn-1",
        model_call_id="mc-retry",
        attempt_no=1,
        model_input={"messages": []},
        sent_http_json={"model": "qwen"},
        ts="2026-10-27T08:00:02.000000Z",
    )
    store.record_model_finished(
        sid,
        role="local",
        turn_id="turn-1",
        model_call_id="mc-retry",
        attempt_no=1,
        status="network",
        elapsed_ns=500_000_000,
        prompt_eval_count=None,
        eval_count=None,
        ts="2026-10-27T08:00:03.000000Z",
    )
    store.record_model_started(
        sid,
        role="local",
        turn_id="turn-1",
        model_call_id="mc-retry",
        attempt_no=2,
        model_input={"messages": []},
        sent_http_json={"model": "qwen"},
        ts="2026-10-27T08:00:04.000000Z",
    )
    store.record_model_finished(
        sid,
        role="local",
        turn_id="turn-1",
        model_call_id="mc-retry",
        attempt_no=2,
        status="ok",
        elapsed_ns=1_500_000_000,
        expected_tool=True,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        prompt_eval_count=800,
        eval_count=120,
        ts="2026-10-27T08:00:06.000000Z",
    )
    store.close_session(sid, reason="answer_limit", env="eval", ts="2026-10-27T08:00:07.000000Z")

    events = [e.to_dict() for e in normalize_journal_events(store, scope_kind="session", scope_id=sid)]
    manifest = _make_base_manifest(run_id="f05-t04-run")
    records = [
        {
            "test_id": "t-retry",
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "session_id": sid,
            "completeness": {"complete": True, "scope_kind": "session", "scope_id": sid, "start_seq": 1, "end_seq": len(events)},
            "new_events": events,
            "judge_results": {"judge-local-answer": _complete_judge_verdict("judge-local-answer")},
            "metric_observations": [],
        }
    ]

    summary = recompute_reproducible_summary(
        manifest,
        records,
        sqlite_engine=engine,
        sqlite_window=("2026-10-27T07:59:00Z", "2026-10-27T08:05:00Z"),
    )
    cycle = summary["cost_and_latency"]["cycle"]
    assert cycle["logical_requests"] == 1  # ONLY mc-retry (preflight sent=False excluded!)
    assert cycle["physical_sends"] == 2  # attempt_no=1 + attempt_no=2
    assert cycle["replies_received"] == 1  # only attempt_no=2 returned ok
    assert cycle["preflight_not_sent"] == 1
    assert cycle["judge_calls"] == 1  # separated from candidate sends!

    # Format denominators count exactly 1 reply (preflight=0, failed attempt=0)!
    assert summary["format_metrics"]["fmt-json"]["denominator"] == 1
    assert summary["format_metrics"]["fmt-json"]["numerator"] == 1
    assert summary["format_metrics"]["fmt-schema"]["denominator"] == 1
    assert summary["format_metrics"]["fmt-schema"]["numerator"] == 1

    # Usage coverage: 1 of 2 sends has known usage -> total_input_tokens=None, confirmed=800, label="1/2"
    tok = cycle["tokens"]
    assert tok["confirmed_input_tokens"] == 800
    assert tok["confirmed_output_tokens"] == 120
    assert tok["total_input_tokens"] is None
    assert tok["total_output_tokens"] is None
    assert tok["usage_coverage"]["known_sends"] == 1
    assert tok["usage_coverage"]["total_sends"] == 2
    assert tok["usage_coverage"]["label"] == "1/2"
    assert tok["usage_coverage"]["ratio"] == pytest.approx(0.5)

    # Cross-check against real U-P3 metrics!
    u_sli = summary["cost_and_latency"]["u_p3_metrics_crosscheck"]["sli"]
    assert u_sli["physical_model_attempts"] == 2
    assert u_sli["logical_model_calls_with_reply"] == 1
    assert u_sli["preflight_not_sent_count"] == 1
    assert u_sli["valid_denominator"] == 1
    engine.dispose()


# ---------------------------------------------------------------------------
# F05-T05: Separate P50/P95, Minimal Path <= 120s & Strictly Measured GPU Cost ($0.50/h)
# ---------------------------------------------------------------------------


def test_f05_t05_latency_percentiles_minimal_path_budget_and_measured_gpu_cost() -> None:
    """F05-T05: Separate P50/P95 with method/unit/n, minimal path <=120s excl human wait, GPU cost strictly measured."""
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    store = JournalStore(engine, env="eval")

    # Session 1: Minimal work path (prompt -> 4 ok logical calls, 1 agent, 1 handle read, 0 questions -> 20s!)
    # Includes explicit measured GPU time (gpu_time_ns)
    s1 = "s-min-1"
    store.open_session(s1, mode="work", env="eval", ts="2026-10-27T09:00:00.000000Z")
    store.record_message(s1, speaker="user", text="Диски на srv-1c?", ts="2026-10-27T09:00:00.000000Z")
    for idx in range(1, 5):
        role = "orchestrator" if idx in (1, 4) else "local"
        store.record_model_finished(
            s1,
            role=role,
            turn_id=f"t-{idx}",
            model_call_id=f"mc-{idx}",
            attempt_no=1,
            status="ok",
            elapsed_ns=4_000_000_000,  # 4s client elapsed
            total_duration=3_500_000_000,  # Ollama engine duration
            gpu_time_ns=1_800_000_000,  # 1.8 s measured GPU -> 4 * 1.8 = 7.2s = 0.002 h -> $0.001 at $0.50/h
            expected_tool=True,
            format_valid=True,
            ts=f"2026-10-27T09:00:{idx * 4:02d}.000000Z",
        )
        if idx == 1:
            store.record_agent_started(s1, run_id="r1", parent_call_id="d1", server_id="srv-1c", task="Диски", ts="2026-10-27T09:00:05.000000Z")
        if idx == 2:
            store.record_tool_finished(
                s1,
                call_id="h1",
                name="host.volumes_usage",
                args={"window": {"start": "2026-10-13T09:00:00Z", "end": "2026-10-27T09:00:00Z"}},
                outcome="ok",
                result={"period": {"start": "2026-10-13T09:00:00Z", "end": "2026-10-27T09:00:00Z"}, "data": [], "warnings": [], "truncated": False},
                run_id="r1",
                ts="2026-10-27T09:00:09.000000Z",
            )
    store.record_message(s1, speaker="assistant", text="Том / занят на 45%.", ts="2026-10-27T09:00:20.000000Z")
    store.close_session(
        s1,
        reason="answer_limit",
        env="eval",
        ts="2026-10-27T09:00:25.000000Z",
        session_duration_ns=25_000_000_000,
    )

    # Session 2: Clarification session with 300s human wait -> MUST be excluded from minimal_work_path P95<=120s!
    # Also has client elapsed_ns AND Ollama total_duration, but NO measured GPU time (gpu_ns=None)!
    s2 = "s-human-wait"
    store.open_session(s2, mode="work", env="eval", ts="2026-10-27T09:01:00.000000Z")
    store.record_message(s2, speaker="user", text="Сколько места на сервере?", ts="2026-10-27T09:01:00.000000Z")
    store.record_question(s2, text="Уточните сервер: srv-1c или acc-01?", wait_id="w-1", ts="2026-10-27T09:01:05.000000Z")
    store.record_model_finished(
        s2,
        role="orchestrator",
        turn_id="t-w1",
        model_call_id="mc-w1",
        attempt_no=1,
        status="ok",
        elapsed_ns=10_000_000_000,  # 10s client elapsed
        total_duration=9_000_000_000,  # Ollama engine duration
        gpu_ns=None,  # NO measured GPU time!
        expected_tool=True,
        format_valid=True,
        ts="2026-10-27T09:06:00.000000Z",
    )
    store.record_message(s2, speaker="assistant", text="Ответ после 5 минут ожидания человека.", ts="2026-10-27T09:06:05.000000Z")
    store.close_session(
        s2,
        reason="answer_limit",
        env="eval",
        ts="2026-10-27T09:06:10.000000Z",
        session_duration_ns=310_000_000_000,
    )

    ev1 = [e.to_dict() for e in normalize_journal_events(store, scope_kind="session", scope_id=s1)]
    ev2 = [e.to_dict() for e in normalize_journal_events(store, scope_kind="session", scope_id=s2)]

    manifest = _make_base_manifest(run_id="f05-t05-run", gpu_rate=0.50)
    records_both = [
        {"test_id": "e2e-min", "test_hash": HEX_A, "variant": "default", "repeat": 1, "kind": "e2e", "session_id": s1, "completeness": {"complete": True, "scope_kind": "session", "scope_id": s1, "start_seq": 1, "end_seq": len(ev1)}, "new_events": ev1, "metric_observations": []},
        {"test_id": "e2e-wait", "test_hash": HEX_B, "variant": "default", "repeat": 1, "kind": "e2e", "session_id": s2, "completeness": {"complete": True, "scope_kind": "session", "scope_id": s2, "start_seq": 1, "end_seq": len(ev2)}, "new_events": ev2, "metric_observations": []},
    ]

    summary = recompute_reproducible_summary(
        manifest,
        records_both,
        sqlite_engine=engine,
        sqlite_window=("2026-10-27T08:59:00Z", "2026-10-27T09:10:00Z"),
    )
    lat = summary["cost_and_latency"]["latency"]

    # Separate series with sample_description, sample_size, unit, method
    assert lat["e2e_sessions"]["sample_size"] == 2
    assert lat["e2e_sessions"]["unit"] == "seconds"
    assert lat["e2e_sessions"]["method"] == "r7_linear_interpolation"
    assert lat["e2e_sessions"]["p95_s"] > 200.0  # Includes 310s session with human wait
    assert lat["e2e_sessions"]["budget_p95_s"] is None

    # Minimal work path excludes human-wait session -> P95 = 20s <= 120s budget!
    assert lat["minimal_work_path"]["sample_size"] == 1
    assert lat["minimal_work_path"]["excluded_count"] == 1
    assert lat["minimal_work_path"]["p50_s"] == pytest.approx(20.0)
    assert lat["minimal_work_path"]["p95_s"] == pytest.approx(20.0)
    assert lat["minimal_work_path"]["budget_p95_s"] == pytest.approx(MINIMAL_PATH_P95_BUDGET_S)
    assert lat["minimal_work_path"]["within_budget"] is True

    # Model call latency separated cleanly
    assert lat["model_physical_attempts"]["sample_size"] == 5
    assert lat["model_logical_calls"]["sample_size"] == 5

    # GPU cost strictly measured at $0.50/h on s1: 7.2s = 0.002h = $0.001 USD
    s1_gpu = summary["cost_and_latency"]["by_test"]["e2e-min::default::r1"]["gpu"]
    assert s1_gpu["currency"] == "USD"
    assert s1_gpu["gpu_hourly_rate_usd"] == pytest.approx(0.50)
    assert s1_gpu["measured_gpu_seconds"] == pytest.approx(7.2)
    assert s1_gpu["total_gpu_hours"] == pytest.approx(0.002)
    assert s1_gpu["total_cost_usd"] == pytest.approx(0.001)

    # Removing GPU measurement (s2 has elapsed_ns=10s & total_duration=9s, NO gpu_ns) -> MUST NEVER fabricate GPU time or USD!
    s2_gpu = summary["cost_and_latency"]["by_test"]["e2e-wait::default::r1"]["gpu"]
    assert s2_gpu["measured_gpu_seconds"] is None
    assert s2_gpu["measured_gpu_hours"] is None
    assert s2_gpu["measured_cost_usd"] is None
    assert s2_gpu["total_gpu_hours"] is None
    assert s2_gpu["total_cost_usd"] is None
    # Diagnostic engine duration is reported separately, never billed!
    assert summary["cost_and_latency"]["by_test"]["e2e-wait::default::r1"]["duration"]["diagnostic_engine_total_duration_s"] == pytest.approx(9.0)

    # Parameterized rate check ($1.00/h doubles cost on s1)
    sum_custom = recompute_reproducible_summary(manifest, [records_both[0]], gpu_hourly_rate_usd=1.00)
    assert sum_custom["cost_and_latency"]["cycle"]["gpu"]["total_cost_usd"] == pytest.approx(0.002)
    engine.dispose()


# ---------------------------------------------------------------------------
# F05-T06: Cross-Cycle Comparison Intersection Across All 7 Dimensions
# ---------------------------------------------------------------------------


def test_f05_t06_cycle_comparison_intersection_and_judge_comparability(tmp_path: Path) -> None:
    """F05-T06: Mutating ID, hash, variants, chain order, repeat, seed, or 5-part RD-001 judge excludes non-comparable items."""
    tid_shared = "main/node-isolate/local/answer-from-return/01-disk-usage"
    seed_1 = compute_seed(tid_shared, 1)

    ref_manifest = _make_base_manifest(
        run_id="ref-accepted",
        leaves=[
            {
                "test_id": tid_shared,
                "test_hash": HEX_A,
                "kind": "node-isolate",
                "applicable_variants": ["default"],
                "chain_turns": [{"test_id": "t1", "variant": "default", "test_hash": HEX_A}, {"test_id": "t2", "variant": "default", "test_hash": HEX_B}],
            }
        ],
        seeds={tid_shared: {"1": seed_1}},
        judge_config=JudgeManifestConfig(
            codex_cli_version="0.172.0",
            execution_flags=JUDGE_REQUIRED_FLAGS,
        ),
    )
    verdict_pass = _complete_judge_verdict("judge-local-answer", all_met=True)
    verdict_fail = _complete_judge_verdict("judge-local-answer", all_met=False, fail_num=1)

    ref_obs = [
        {
            "test_id": tid_shared,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "seed": seed_1,
            "metric_observations": [
                {"test_id": tid_shared, "test_hash": HEX_A, "variant": "default", "repeat": 1, "seed": seed_1, "metric": "judge-local-answer", "status": "pass", "judge_verdict": verdict_pass, "rubric_hash": verdict_pass["rubric_hash"]},
                # Scripted fixture MUST be excluded from candidate shares!
                {"test_id": "sys-scripted", "test_hash": HEX_C, "variant": "default", "repeat": 1, "seed": 7, "metric": "judge-local-answer", "status": "fail", "is_fixture": True, "fixture_source": "scripted://i06"},
            ],
        }
    ]

    # 1. Reordered judge CLI flags (same normalized set) -> STILL COMPARABLE!
    reordered_flags = (
        "--skip-git-repo-check",
        "-c",
        f'model_reasoning_effort="{JUDGE_REASONING_EFFORT}"',
        "--ignore-user-config",
        "-m",
        JUDGE_MODEL,
        "--sandbox",
        "read-only",
        "--ephemeral",
    )
    cur_same_manifest = _make_base_manifest(
        run_id="cur-comparable",
        leaves=ref_manifest["selection"]["selected_leaves"],
        seeds={tid_shared: {"1": seed_1}},
        judge_config=JudgeManifestConfig(
            codex_cli_version="0.172.0",
            execution_flags=reordered_flags,
        ),
    )
    cur_obs_regressed = [
        {
            "test_id": tid_shared,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "seed": seed_1,
            "metric_observations": [
                {"test_id": tid_shared, "test_hash": HEX_A, "variant": "default", "repeat": 1, "seed": seed_1, "metric": "judge-local-answer", "status": "fail", "judge_verdict": verdict_fail, "rubric_hash": verdict_fail["rubric_hash"]},
            ],
        }
    ]
    cmp_ok = compare_cycles((cur_same_manifest, cur_obs_regressed), (ref_manifest, ref_obs))
    assert cmp_ok["status"] == "comparable"
    m_cmp = cmp_ok["metrics"]["judge-local-answer"]
    assert m_cmp["reference_fraction"]["numerator"] == 1
    assert m_cmp["reference_fraction"]["denominator"] == 1
    assert m_cmp["current_intersection_fraction"]["numerator"] == 0
    assert m_cmp["current_intersection_fraction"]["denominator"] == 1
    assert m_cmp["delta_pp"] == pytest.approx(-100.0)
    assert len(m_cmp["regressed_tests"]) == 1
    assert m_cmp["regressed_tests"][0]["test_id"] == tid_shared
    assert m_cmp["current_full_portion"]["denominator"] == 1
    assert any(e["reason"] == "scripted_fixture_excluded" for e in cmp_ok["excluded_non_comparable"])

    # 2. Mutate each comparability dimension one-by-one -> MUST yield empty intersection ("no_comparable_observations")!
    mutations: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = [
        (
            "test_id",
            _make_base_manifest(
                run_id="mut-id",
                leaves=[{"test_id": "other/leaf", "test_hash": HEX_A, "applicable_variants": ["default"]}],
                seeds={"other/leaf": {"1": seed_1}},
            ),
            [{"test_id": "other/leaf", "test_hash": HEX_A, "variant": "default", "repeat": 1, "seed": seed_1, "metric_observations": [{"test_id": "other/leaf", "test_hash": HEX_A, "variant": "default", "repeat": 1, "seed": seed_1, "metric": "judge-local-answer", "status": "pass", "judge_verdict": verdict_pass}]}],
        ),
        (
            "test_hash",
            _make_base_manifest(
                run_id="mut-hash",
                leaves=[{**ref_manifest["selection"]["selected_leaves"][0], "test_hash": HEX_B}],
                seeds={tid_shared: {"1": seed_1}},
            ),
            cur_obs_regressed,
        ),
        (
            "applicable_variants",
            _make_base_manifest(
                run_id="mut-vars",
                leaves=[{**ref_manifest["selection"]["selected_leaves"][0], "applicable_variants": ["default", "B"]}],
                seeds={tid_shared: {"1": seed_1}},
            ),
            cur_obs_regressed,
        ),
        (
            "chain_turn_order",
            _make_base_manifest(
                run_id="mut-chain",
                leaves=[
                    {
                        **ref_manifest["selection"]["selected_leaves"][0],
                        "chain_turns": [
                            {"test_id": "t2", "variant": "default", "test_hash": HEX_B},
                            {"test_id": "t1", "variant": "default", "test_hash": HEX_A},
                        ],
                    }
                ],
                seeds={tid_shared: {"1": seed_1}},
            ),
            cur_obs_regressed,
        ),
        (
            "repeat",
            _make_base_manifest(
                run_id="mut-rep",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"2": seed_1}},
            ),
            [{"test_id": tid_shared, "test_hash": HEX_A, "variant": "default", "repeat": 2, "seed": seed_1, "metric_observations": [{"test_id": tid_shared, "test_hash": HEX_A, "variant": "default", "repeat": 2, "seed": seed_1, "metric": "judge-local-answer", "status": "pass", "judge_verdict": verdict_pass}]}],
        ),
        (
            "seed",
            _make_base_manifest(
                run_id="mut-seed",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"1": seed_1 + 999}},
            ),
            cur_obs_regressed,
        ),
        (
            "judge_cli_version",
            _make_base_manifest(
                run_id="mut-cli",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"1": seed_1}},
                judge_config=JudgeManifestConfig(codex_cli_version="0.173.0"),
            ),
            cur_obs_regressed,
        ),
        (
            "judge_model",
            _make_base_manifest(
                run_id="mut-jmodel",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"1": seed_1}},
                judge_config=JudgeManifestConfig(codex_cli_version="0.172.0", model="gpt-6.3-other"),
            ),
            cur_obs_regressed,
        ),
        (
            "judge_effort",
            _make_base_manifest(
                run_id="mut-effort",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"1": seed_1}},
                judge_config=JudgeManifestConfig(codex_cli_version="0.172.0", model_reasoning_effort="high"),
            ),
            cur_obs_regressed,
        ),
        (
            "judge_flags",
            _make_base_manifest(
                run_id="mut-flags",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"1": seed_1}},
                judge_config=JudgeManifestConfig(codex_cli_version="0.172.0", execution_flags=("--ephemeral",)),
            ),
            cur_obs_regressed,
        ),
        (
            "judge_instruction_hash",
            _make_base_manifest(
                run_id="mut-instr",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"1": seed_1}},
                judge_config=JudgeManifestConfig(codex_cli_version="0.172.0", instruction_sha256=HEX_C),
            ),
            cur_obs_regressed,
        ),
        (
            "judge_rubric_hash",
            _make_base_manifest(
                run_id="mut-rubric",
                leaves=ref_manifest["selection"]["selected_leaves"],
                seeds={tid_shared: {"1": seed_1}},
                judge_config=JudgeManifestConfig(
                    codex_cli_version="0.172.0",
                    rubric_hashes={**JudgeManifestConfig().rubric_hashes, "judge-local-answer": HEX_C},
                ),
            ),
            [
                {
                    "test_id": tid_shared,
                    "test_hash": HEX_A,
                    "variant": "default",
                    "repeat": 1,
                    "seed": seed_1,
                    "metric_observations": [
                        {"test_id": tid_shared, "test_hash": HEX_A, "variant": "default", "repeat": 1, "seed": seed_1, "metric": "judge-local-answer", "status": "pass", "judge_verdict": verdict_pass, "rubric_hash": HEX_C}
                    ],
                }
            ],
        ),
    ]

    for label, mut_manifest, mut_obs in mutations:
        cmp_mut = compare_cycles((mut_manifest, mut_obs), (ref_manifest, ref_obs))
        assert cmp_mut["metrics"]["judge-local-answer"]["status"] == "no_comparable_observations", f"Expected empty intersection on {label}"
        assert cmp_mut["status"] == "no_comparable_observations"
        assert cmp_mut["metrics"]["judge-local-answer"]["excluded_non_comparable"], f"Missing exclusion reason for {label}"

    # 3. Re-evaluation under explicit shared judge conditions restores comparability and records conditions!
    mut_cli_manifest = mutations[6][1]
    shared_jcfg = JudgeManifestConfig(codex_cli_version="0.173.0")
    cmp_reeval = compare_cycles(
        (mut_cli_manifest, cur_obs_regressed),
        (ref_manifest, ref_obs),
        shared_reeval_judge_config=shared_jcfg,
    )
    assert cmp_reeval["status"] == "comparable"
    assert cmp_reeval["reevaluation_conditions"]["codex_cli_version"] == "0.173.0"

    # 4. Both previous_accepted AND baseline handled; missing references explicitly reported!
    both_missing = compare_with_references((cur_same_manifest, cur_obs_regressed))
    assert both_missing["previous_accepted"]["available"] is False
    assert both_missing["baseline"]["available"] is False
    assert both_missing["previous_accepted"]["reason"] == "no_previous_accepted_cycle"
    assert both_missing["baseline"]["reason"] == "no_baseline_cycle"

    both_present = compare_with_references(
        (cur_same_manifest, cur_obs_regressed),
        previous_accepted=(ref_manifest, ref_obs),
        baseline=(ref_manifest, ref_obs),
    )
    assert both_present["previous_accepted"]["available"] is True
    assert both_present["baseline"]["available"] is True
    assert both_present["auto_rollback"] is False


# ---------------------------------------------------------------------------
# F05-T07: Exact §3.1 & >5 pp Signal Triad + Diagnostic Non-Alerting
# ---------------------------------------------------------------------------


def test_f05_t07_regression_signals_triad_and_diagnostic_separation() -> None:
    """F05-T07: orch-agent-choice 95->90 = 0 signals; fmt-* 99->95 = absolute ONLY; small class >5pp = relative; diagnostic = 0."""
    # 1. Direct exact signal checks
    # 1a. orch-agent-choice 95% -> 90%: delta=-5.0 (NOT < -5.0) AND 0.90 (NOT < 0.90) => 0 signals!
    sig_orch = evaluate_primary_signals(metric="orch-agent-choice", current_value=0.90, delta_pp=-5.0)
    assert sig_orch == []

    # 1b. fmt-json / fmt-schema 99% -> 95%: delta=-4.0 (NOT < -5.0) AND 0.95 < 0.97 => absolute signal ONLY!
    for fm in ("fmt-json", "fmt-schema"):
        sig_fmt = evaluate_primary_signals(metric=fm, current_value=0.95, delta_pp=-4.0)
        assert len(sig_fmt) == 1
        assert sig_fmt[0]["kind"] == "below_section_3_1_threshold"
        assert sig_fmt[0]["auto_rollback"] is False

    # 1c. Small primary class (3/3 -> 2/3, -33.33 pp) on primary metric without abs threshold -> relative signal!
    sig_small = evaluate_primary_signals(metric="orch-no-delegation", current_value=2 / 3, delta_pp=-33.333333)
    assert len(sig_small) == 1
    assert sig_small[0]["kind"] == "relative_drop_gt_5pp"
    assert sig_small[0]["auto_rollback"] is False

    # 1d. Diagnostic metric dropping 100% -> 20% => ZERO signals!
    for diag_m in ("cur-deny", "cur-fields", "insp-checklist", "judge-readability"):
        assert evaluate_primary_signals(metric=diag_m, current_value=0.20, delta_pp=-80.0) == []

    # 2. Full end-to-end cycle comparison verifying the exact F05-T07 triad!
    leaves: list[dict[str, Any]] = [
        {"test_id": f"orch-{i}", "test_hash": HEX_A, "applicable_variants": ["default"]}
        for i in range(1, 21)
    ] + [
        {"test_id": f"small-{i}", "test_hash": HEX_B, "applicable_variants": ["default"]}
        for i in range(1, 4)
    ] + [
        {"test_id": f"diag-{i}", "test_hash": HEX_C, "applicable_variants": ["default"]}
        for i in range(1, 4)
    ]
    seeds = {str(leaf["test_id"]): {"1": compute_seed(str(leaf["test_id"]), 1)} for leaf in leaves}
    ref_m = _make_base_manifest(run_id="t07-ref", leaves=leaves, seeds=seeds)
    cur_m = _make_base_manifest(run_id="t07-cur", leaves=leaves, seeds=seeds)

    def _build_obs(
        orch_pass_count: int,
        fmt_pass_count: int,
        small_pass_count: int,
        diag_pass_count: int,
        prefix: str,
    ) -> list[dict[str, Any]]:
        recs: list[dict[str, Any]] = []
        # 20 orch-agent-choice units
        for i in range(1, 21):
            tid = f"orch-{i}"
            recs.append(
                {
                    "test_id": tid,
                    "test_hash": HEX_A,
                    "variant": "default",
                    "repeat": 1,
                    "seed": seeds[tid]["1"],
                    "metric_observations": [
                        {"test_id": tid, "test_hash": HEX_A, "variant": "default", "repeat": 1, "metric": "orch-agent-choice", "status": "pass" if i <= orch_pass_count else "fail"}
                    ],
                }
            )
        # 3 small primary class units (`orch-no-delegation`, no abs threshold)
        for i in range(1, 4):
            tid = f"small-{i}"
            recs.append(
                {
                    "test_id": tid,
                    "test_hash": HEX_B,
                    "variant": "default",
                    "repeat": 1,
                    "seed": seeds[tid]["1"],
                    "metric_observations": [
                        {"test_id": tid, "test_hash": HEX_B, "variant": "default", "repeat": 1, "metric": "orch-no-delegation", "status": "pass" if i <= small_pass_count else "fail"}
                    ],
                }
            )
        # 3 diagnostic units (`cur-deny`)
        for i in range(1, 4):
            tid = f"diag-{i}"
            recs.append(
                {
                    "test_id": tid,
                    "test_hash": HEX_C,
                    "variant": "default",
                    "repeat": 1,
                    "seed": seeds[tid]["1"],
                    "metric_observations": [
                        {"test_id": tid, "test_hash": HEX_C, "variant": "default", "repeat": 1, "metric": "cur-deny", "status": "pass" if i <= diag_pass_count else "fail", "is_diagnostic": True}
                    ],
                }
            )
        # 100 format turns in one complete session
        fmt_events: list[dict[str, Any]] = [
            {"event_id": f"{prefix}-open", "scope_kind": "session", "scope_id": f"{prefix}-s", "seq": 1, "kind": "session.opened", "payload": {"mode": "work"}}
        ]
        for i in range(1, 101):
            ok_fmt = i <= fmt_pass_count
            fmt_events.append(
                {
                    "event_id": f"{prefix}-mf-{i}",
                    "scope_kind": "session",
                    "scope_id": f"{prefix}-s",
                    "seq": i + 1,
                    "kind": "model.finished",
                    "role": "local",
                    "model_call_id": f"{prefix}-mc-{i}",
                    "attempt_no": 1,
                    "payload": {
                        "status": "ok",
                        "expected_tool": True,
                        "format_valid": ok_fmt,
                        "fmt_json": ok_fmt,
                        "fmt_schema": ok_fmt,
                        "executed": ok_fmt,
                    },
                }
            )
        fmt_events.append(
            {"event_id": f"{prefix}-close", "scope_kind": "session", "scope_id": f"{prefix}-s", "seq": 102, "kind": "session.closed", "payload": {"reason": "answer_limit"}}
        )
        recs.append(
            {
                "test_id": "fmt-batch",
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "session_id": f"{prefix}-s",
                "completeness": {"complete": True, "scope_kind": "session", "scope_id": f"{prefix}-s", "start_seq": 1, "end_seq": 102},
                "new_events": fmt_events,
                "metric_observations": [],
            }
        )
        return recs

    ref_obs = _build_obs(orch_pass_count=19, fmt_pass_count=99, small_pass_count=3, diag_pass_count=3, prefix="ref")
    cur_obs = _build_obs(orch_pass_count=18, fmt_pass_count=95, small_pass_count=2, diag_pass_count=1, prefix="cur")

    cmp = compare_cycles((cur_m, cur_obs), (ref_m, ref_obs), reference_role="previous_accepted")

    # 1. orch-agent-choice 19/20 (95%) -> 18/20 (90%): ZERO signals!
    assert cmp["metrics"]["orch-agent-choice"]["delta_pp"] == pytest.approx(-5.0)
    assert cmp["metrics"]["orch-agent-choice"]["signals"] == []

    # 2. fmt-json & fmt-schema 99/100 (99%) -> 95/100 (95%): ABSOLUTE signal ONLY!
    for fm in ("fmt-json", "fmt-schema"):
        assert cmp["metrics"][fm]["delta_pp"] == pytest.approx(-4.0)
        sigs = cmp["metrics"][fm]["signals"]
        assert len(sigs) == 1
        assert sigs[0]["kind"] == "below_section_3_1_threshold"

    # 3. Small primary class 3/3 -> 2/3 (-33.33 pp): RELATIVE signal!
    small_sigs = cmp["metrics"]["orch-no-delegation"]["signals"]
    assert len(small_sigs) == 1
    assert small_sigs[0]["kind"] == "relative_drop_gt_5pp"

    # 4. Diagnostic metric 3/3 -> 1/3: ZERO signals!
    assert cmp["metrics"]["cur-deny"]["signals"] == []
    assert cmp["auto_rollback"] is False

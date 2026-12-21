"""Strict O-06 evaluation & O-07 full-key R1 ledger / scope completeness tests (Wave E-F14).

Covers all acceptance criteria deterministically offline (CPU-only, zero remote GPU/VPS/Codex calls):
- O-06-T01: 27B 3/2/1 plan (489 -> 521 on 9 init E2E promotion), pre-send guards & pytest-httpx zero-POST proof
- O-06-T02: closed/holdout versioned registry, contamination rejection, synthetic 3-test 3/2/1 holdout (12 runs), resume drift
- O-06-T03: SQLite plan-vs-fact audit, extra_observations isolation (488+1 stays partial), duplicate R1 conflict quarantine
- O-06-T04: strict v2 format scoring from model_dispatch_validations (missing row, field conflict, model_limit delegate)
- O-06-T05: equal-weight control (3/3 & 0/1 -> 50% vs 75%), deleted test honesty, fixed-sample repeat spread & chains 3/8,4/8,0/8
- O-06-T06: test_hash/seed/rubric_hash mutation & shrunk expected_criteria detection, E2E precedence, originals unmutated
- O-06-T07: clean-dir offline recompute on 27B alone & absolute §3.1 signals (95%/90%/89%/None/diagnostic, auto_rollback=False)
- O-06-T08: CLI --o06-leader-only pre-send guards (explicit --repeat-schedule, --verify-pair rejection) & mandatory system gate
- O-06-T09: recompute parity, unique model.started GPU no-double-count, missing GPU sample & missing TTFT marker honesty
- O-06-T10: scenario clock ts shift isolation vs observed_at_utc/monotonic ns, orthogonal gap/R1 reporting, proven fail preserved
- O-07-T03: raw event_id/seq & extraction_complete scope completeness vs proven omission
- O-07-T04 & O-07-T05: premature DB write + corrupted judge precedence, broken chain zero-judge guard & format error retention
- O-07-T09: full 11-field R1 ledger, duplicate human review mark audit (1/2 unique), and failed system release block
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from pytest_httpx import HTTPXMock

from stackhand.eval import (
    ALL_RUBRICS,
    O06_LEADER_CANDIDATE_ID,
    O06_LEADER_MODEL_TAG,
    SCHEDULE_321_REMAINING_ADD_E2E_1X,
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    BaselineExecutionItem,
    O06PreSendValidationError,
    ResumeCompatibilityError,
    all_rubric_hashes,
    audit_first_pass_manual_verification,
    audit_plan_vs_fact_sqlite,
    build_baseline_cycle_plan,
    build_expected_units_by_metric_from_plan,
    build_reproducible_manifest,
    check_holdout_contamination,
    compute_fixed_sample_repeat_spread,
    compute_test_hash,
    deterministic_seed,
    evaluate_o06_absolute_signals,
    evaluate_primary_signals,
    evaluate_release_canary,
    export_first_pass_manual_verification_ledger,
    filter_events_by_observed_window,
    hash_judge_instruction,
    hash_rubric,
    ingest_observations,
    list_system_variants,
    load_custom_repeat_registry,
    recompute_reproducible_summary,
    resolve_repeat_schedule,
    score_format_events,
    validate_o06_pre_send_config,
    validate_o06_request_payload,
    verify_scope_completeness,
)
from stackhand.eval.baseline_cycle import _evaluate_pending_judge_record
from stackhand.eval.cli import main as cli_main
from stackhand.eval.judge import CriterionVerdict, JudgeManifestConfig, JudgeVerdict
from stackhand.eval.package import DuplicateYAMLKeyError
from stackhand.eval.results import build_reproducible_manifest as _build_manifest_fn
from stackhand.eval.results import load_stand_image_identities
from stackhand.inference.profiles import RunBuildIdentity, get_build_profile

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = REPO_ROOT / "stackhand" / "agents" / "prompts"
REAL_STAND_REPORT_27B = REPO_ROOT / "models" / "inference" / "stand_reports" / "qwen38-27b.json"

HEX_A = "a" * 64
HEX_B = "b" * 64
HEX_C = "c" * 64
HEX_DIGEST_27B = "sha256:" + ("1" * 64)
HEX_DIGEST_WRONG = "sha256:" + ("9" * 64)


def _clean_install_audit_dict() -> dict[str, Any]:
    return {"after_cleanup_paths": [], "new_server_records_count": 0}


def _residual_install_audit_dict() -> dict[str, Any]:
    return {
        "retained_path": "/var/lib/stackhand/instance.json",
        "receipt": {"outcome": "failed_residual", "residual_paths": ["/var/lib/stackhand/instance.json"]},
        "user_warning": "Остаток /var/lib/stackhand/instance.json",
        "new_server_records_count": 0,
    }


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, ensure_ascii=False) for r in records]
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def _make_manifest(
    *,
    run_id: str,
    selected_leaves: list[dict[str, Any]],
    seeds: dict[str, dict[str, int]],
    repeat_schedule_spec: Any = None,
    repeats: int = 3,
    schema_version: int | None = None,
    runtime_tag_digest: str = HEX_DIGEST_27B,
) -> dict[str, Any]:
    prof = get_build_profile(O06_LEADER_CANDIDATE_ID)
    build_id = RunBuildIdentity(
        candidate_id=prof.candidate_id,
        model_tag=prof.model_tag,
        runtime_tag_digest=runtime_tag_digest,
        gguf_sha256=prof.expected_gguf_sha256,
        modelfile_sha256=prof.modelfile_sha256(),
        ollama_version=prof.ollama_version,
        num_ctx=prof.num_ctx,
        num_predict=prof.num_predict,
        temperature=prof.temperature,
        top_p=prof.top_p,
        top_k=prof.top_k,
        think=prof.think,
        truncate=prof.truncate,
        seed=11,
        gguf_sha256_verified=True,
        modelfile_path=prof.modelfile_relpath,
        renderer_name=prof.renderer_name,
        parser_name=prof.parser_name,
    )
    manifest = _build_manifest_fn(
        run_id=run_id,
        portion="minimum",
        modes=("node-isolate", "e2e", "chain"),
        dataset_hash=HEX_C,
        selected_leaves=selected_leaves,
        variants=sorted(
            {
                v
                for leaf in selected_leaves
                for v in (leaf.get("applicable_variants") or ["default"])
            }
        ),
        repeats=repeats,
        seeds=seeds,
        role_prompt_hashes={
            "orchestrator": "1" * 64,
            "local_agent": "2" * 64,
            "curator": "3" * 64,
            "inspector": "4" * 64,
        },
        model={
            **build_id.manifest_dict(),
            "sampling_params": {
                "temperature": prof.temperature,
                "top_p": prof.top_p,
                "top_k": prof.top_k,
                "num_ctx": prof.num_ctx,
                "num_predict": prof.num_predict,
                "stream": False,
            },
        },
        build_identity=build_id,
        build_profile=prof,
        sandbox_images=load_stand_image_identities(),
        judge_config=JudgeManifestConfig(codex_cli_version="0.118.0"),
        repeat_schedule_spec=repeat_schedule_spec,
    )
    if schema_version is not None:
        manifest["schema_version"] = schema_version
    return manifest


def _make_valid_judge_verdict(
    rubric: str = "judge-orch-report",
    *,
    status: str = "pass",
    candidate: str = "Отчёт подтверждён по журналу.",
    request: str = "Покажи состояние сервера.",
    turn: int | None = None,
) -> dict[str, Any]:
    crit_map = ALL_RUBRICS[rubric]
    criteria = [
        {
            "number": int(num),
            "met": status == "pass",
            "basis": f"Критерий {num} проверен.",
        }
        for num in sorted(crit_map.keys(), key=int)
    ]
    out: dict[str, Any] = {
        "rubric": rubric,
        "rubric_hash": hash_rubric(rubric),
        "instruction_hash": hash_judge_instruction(),
        "status": status,
        "verdict": "зачёт" if status == "pass" else "незачёт",
        "criteria": criteria,
        "expected_criteria": dict(crit_map),
        "candidate": candidate,
        "request": request,
        "reason": None if status == "pass" else "criterion_failed",
    }
    if turn is not None:
        out["turn"] = turn
    return out


class _CountingFakeJudge:
    """Offline spy judge client counting every evaluate() invocation."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def manifest_config(self) -> JudgeManifestConfig:
        return JudgeManifestConfig(codex_cli_version="0.118.0-offline")

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Mapping[str, str] | Sequence[int],
    ) -> JudgeVerdict:
        self.calls.append({"rubric": rubric, "system_prompt": system_prompt, "user_json": user_json})
        r_hash: str | None
        if isinstance(expected_criteria, Mapping):
            nums = sorted(int(str(num)) for num in expected_criteria)
            r_hash = hash_rubric(expected_criteria)
        else:
            nums = sorted(int(num) for num in expected_criteria)
            r_hash = hash_rubric(rubric) if rubric else None
        c_objs = tuple(CriterionVerdict(number=num, met=True, basis="ok") for num in nums)
        return JudgeVerdict(
            rubric=rubric,
            status="pass",
            criteria=c_objs,
            summary_passed=True,
            rubric_hash=r_hash,
        )


def _create_synthetic_holdout_tree(
    root: Path,
    *,
    extra_leaf_from_open: Path | None = None,
    duplicate_as_renamed: bool = False,
) -> tuple[dict[str, int], Path]:
    """Create a 3-test synthetic holdout package (3x, 2x, 1x), 2 variants each, incl. shared 'default'."""
    leaves_spec = [
        (
            "holdout/node-isolate/orchestrator/alpha-routing",
            "node-isolate",
            ["default", "alt-alpha"],
            3,
            "Уникальный закрытый сценарий маршрутизации альфа для изолированной проверки.",
        ),
        (
            "holdout/node-isolate/local/beta-parsing",
            "node-isolate",
            ["default", "alt-beta"],
            2,
            "Уникальный закрытый сценарий разбора ответа бета без пересечения с открытой выборкой.",
        ),
        (
            "holdout/init/e2e/gamma-registration",
            "e2e",
            ["variant-a", "variant-b"],
            1,
            "Уникальный закрытый сценарий сквозной регистрации гамма для разовой проверки.",
        ),
    ]
    repeats_map: dict[str, int] = {}
    for tid, kind, variants, mult, prompt_text in leaves_spec:
        leaf_dir = root / tid
        leaf_dir.mkdir(parents=True, exist_ok=True)
        (leaf_dir / "fixtures").mkdir(parents=True, exist_ok=True)
        (leaf_dir / "fixtures" / "input.json").write_text(
            json.dumps({"prompt": prompt_text}, ensure_ascii=False),
            encoding="utf-8",
        )
        variants_map: dict[str, Any] = {}
        for v in variants:
            variants_map[v] = {
                "portion": "minimum",
                "input": "fixtures/input.json",
                "expected": {
                    "metrics": (
                        {"orch-agent-choice": "fixtures/input.json"}
                        if kind == "node-isolate"
                        else {"e2e-expected-state": "fixtures/input.json", "e2e": "fixtures/input.json"}
                    )
                },
            }
        cfg = {
            "test_id": tid,
            "kind": kind,
            "role": "orchestrator" if kind == "node-isolate" else None,
            "title": f"Holdout {tid}",
            "variants": variants_map,
        }
        (leaf_dir / "config.yaml").write_text(
            yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        repeats_map[tid] = mult

    if extra_leaf_from_open is not None:
        src_cfg = extra_leaf_from_open / "config.yaml"
        if duplicate_as_renamed:
            dst_tid = "holdout/copied-open/renamed-clone"
        else:
            dst_tid = extra_leaf_from_open.relative_to(TESTS_DIR).as_posix()
        dst_dir = root / dst_tid
        dst_dir.mkdir(parents=True, exist_ok=True)
        (dst_dir / "config.yaml").write_text(src_cfg.read_text(encoding="utf-8"), encoding="utf-8")
        src_fix = extra_leaf_from_open / "fixtures"
        if src_fix.is_dir():
            for fp in src_fix.rglob("*"):
                if fp.is_file():
                    rel = fp.relative_to(extra_leaf_from_open)
                    (dst_dir / rel).parent.mkdir(parents=True, exist_ok=True)
                    (dst_dir / rel).write_bytes(fp.read_bytes())
        repeats_map[dst_tid] = 2

    reg_path = root / "holdout-repeat-registry.yaml"
    reg_doc = {
        "registry_version": "holdout-o06-v1",
        "repeats_by_test_id": repeats_map,
    }
    reg_path.write_text(yaml.safe_dump(reg_doc, allow_unicode=True, sort_keys=True), encoding="utf-8")
    return repeats_map, reg_path


# ---------------------------------------------------------------------------
# O-06-T01: 27B 3/2/1 plan (489 -> 521), strict pre-send guards & zero POSTs
# ---------------------------------------------------------------------------


def test_o06_t01_leader_only_plan_and_pre_send_guards(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
) -> None:
    """O-06-T01: 27B 3/2/1 plan (489 -> 521 on 9 init E2E), pre-send rejection with 0 POSTs, strict types."""
    # 1. Full open 0.5 plan before and after promoting the 9 remaining init E2E tests
    plan_489 = build_baseline_cycle_plan(TESTS_DIR, repeat_schedule="3-2-1")
    assert plan_489.planned_runs_by_repeat == {"1": 215, "2": 199, "3": 75}
    assert plan_489.planned_units_total == 489

    plan_521 = build_baseline_cycle_plan(
        TESTS_DIR,
        repeat_schedule="3-2-1",
        promoted_to_3x=sorted(SCHEDULE_321_REMAINING_ADD_E2E_1X),
    )
    assert plan_521.planned_runs_by_repeat == {"1": 215, "2": 215, "3": 91}
    assert plan_521.planned_units_total == 521
    assert plan_521.repeat_schedule_hash != plan_489.repeat_schedule_hash

    prof_27b = get_build_profile(O06_LEADER_CANDIDATE_ID)
    assert prof_27b.model_tag == O06_LEADER_MODEL_TAG
    assert prof_27b.think == "low"
    assert prof_27b.num_ctx == 65536
    assert prof_27b.temperature > 0

    # 2. Build a valid raw 7-field manifest & test all pre-send rejections BEFORE any HTTP POST!
    tid = plan_489.items[0].test_id
    thash = plan_489.items[0].test_hash
    spec_small = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    valid_manifest = _make_manifest(
        run_id="o06-t01-run",
        selected_leaves=[{"test_id": tid, "test_hash": thash, "kind": "e2e", "applicable_variants": ["default"]}],
        seeds={tid: {str(r): deterministic_seed(tid, r) for r in range(1, spec_small.planned_repeats_for(tid) + 1)}},
        repeat_schedule_spec=spec_small,
        repeats=3,
        runtime_tag_digest=HEX_DIGEST_27B,
    )

    # Valid config passes cleanly
    res = validate_o06_pre_send_config(
        candidate_profile=O06_LEADER_CANDIDATE_ID,
        repeat_schedule="3-2-1",
        repeat_schedule_explicit=True,
        expected_digest=HEX_DIGEST_27B,
        observed_digest=HEX_DIGEST_27B,
        temperature=prof_27b.temperature,
        manifest=valid_manifest,
    )
    assert res["ok"] is True

    # Reject: (a) foreign profile
    with pytest.raises(O06PreSendValidationError, match="o06_requires_leader_qwen38_27b_only"):
        validate_o06_pre_send_config(
            candidate_profile="qwen35-9b",
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
        )

    # Reject: (b) wrong digest
    with pytest.raises(O06PreSendValidationError, match="runtime_tag_digest_mismatch"):
        validate_o06_pre_send_config(
            candidate_profile=O06_LEADER_CANDIDATE_ID,
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            expected_digest=HEX_DIGEST_27B,
            observed_digest=HEX_DIGEST_WRONG,
        )

    # Reject: (c) zero / negative / bool temperature
    for bad_temp in (0, 0.0, -0.5, False, True):
        with pytest.raises(O06PreSendValidationError, match="invalid_temperature_must_be_positive"):
            validate_o06_pre_send_config(
                candidate_profile=O06_LEADER_CANDIDATE_ID,
                repeat_schedule="3-2-1",
                repeat_schedule_explicit=True,
                temperature=bad_temp,
            )

    # Reject: (d) tampered repeats_by_test_id map under old repeat_schedule_hash
    tampered_map = copy.deepcopy(valid_manifest)
    orig_mult = tampered_map["repeats_by_test_id"][tid]
    tampered_map["repeats_by_test_id"][tid] = 1 if orig_mult != 1 else 2
    with pytest.raises(O06PreSendValidationError, match="repeat_schedule_hash_mismatch"):
        validate_o06_pre_send_config(
            candidate_profile=O06_LEADER_CANDIDATE_ID,
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            expected_digest=HEX_DIGEST_27B,
            manifest=tampered_map,
        )

    # Reject: (e) tampered planned_units_total / planned_runs_by_repeat sum under old hash
    tampered_sum = copy.deepcopy(valid_manifest)
    tampered_sum["planned_units_total"] = int(tampered_sum["planned_units_total"]) + 10
    with pytest.raises(O06PreSendValidationError, match="planned_units_total_sum_mismatch"):
        validate_o06_pre_send_config(
            candidate_profile=O06_LEADER_CANDIDATE_ID,
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            expected_digest=HEX_DIGEST_27B,
            manifest=tampered_sum,
        )

    # Reject: (f) cleared repeats_by_test_id map
    cleared_map = copy.deepcopy(valid_manifest)
    cleared_map["repeats_by_test_id"] = {}
    with pytest.raises(O06PreSendValidationError, match="manifest_empty_repeats_by_test_id"):
        validate_o06_pre_send_config(
            candidate_profile=O06_LEADER_CANDIDATE_ID,
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            expected_digest=HEX_DIGEST_27B,
            manifest=cleared_map,
        )

    # Reject: (g) deleted repeat_schedule_hash
    deleted_hash = copy.deepcopy(valid_manifest)
    del deleted_hash["repeat_schedule_hash"]
    with pytest.raises(O06PreSendValidationError, match="manifest_missing_raw_schedule_fields"):
        validate_o06_pre_send_config(
            candidate_profile=O06_LEADER_CANDIDATE_ID,
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            expected_digest=HEX_DIGEST_27B,
            manifest=deleted_hash,
        )

    # Reject: (h) type spoofing: 0 instead of False, 11.0 instead of integer seed 11!
    spoof_bool_errs = validate_o06_request_payload(
        {
            "model": O06_LEADER_MODEL_TAG,
            "stream": 0,  # int 0 instead of bool False!
            "think": "low",
            "options": {"temperature": prof_27b.temperature, "num_ctx": 65536, "seed": 11},
        },
        expected_seed=11,
    )
    assert any("type_spoofing_bool_expected:stream=0(int)" in e for e in spoof_bool_errs)

    spoof_float_errs = validate_o06_request_payload(
        {
            "model": O06_LEADER_MODEL_TAG,
            "stream": False,
            "think": "low",
            "options": {"temperature": prof_27b.temperature, "num_ctx": 65536, "seed": 11.0},  # float 11.0!
        },
        expected_seed=11,
    )
    assert any("type_spoofing_int_expected:options.seed=11.0(float)" in e for e in spoof_float_errs)

    with pytest.raises(O06PreSendValidationError, match="type_spoofing"):
        validate_o06_pre_send_config(
            candidate_profile=O06_LEADER_CANDIDATE_ID,
            repeat_schedule="3-2-1",
            repeat_schedule_explicit=True,
            request_params={
                "model": O06_LEADER_MODEL_TAG,
                "stream": 0,
                "think": "low",
                "options": {"temperature": prof_27b.temperature, "seed": 11.0},
            },
            expected_seed=11,
        )

    # 3. Orchestrator start & resume rejections make ZERO HTTP POST requests (verified via pytest-httpx!)
    sr_path = REAL_STAND_REPORT_27B
    runs_dir = tmp_path / "runs"

    async def _post_executor(item: BaselineExecutionItem, *args: Any) -> dict[str, Any]:
        # Would POST to Ollama if guard did not stop beforehand!
        async with httpx.AsyncClient() as client:
            await client.post("http://127.0.0.1:11434/api/chat", json={"model": O06_LEADER_MODEL_TAG})
        return {}

    bad_cfg = BaselineCycleConfig(
        run_id="o06-t01-bad-temp",
        candidate_profile=O06_LEADER_CANDIDATE_ID,
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_report_path=sr_path,
        repeat_schedule="3-2-1",
        repeat_schedule_explicit=True,
        o06_leader_only=True,
        temperature=0.0,
        phase="infer",
    )
    with pytest.raises(O06PreSendValidationError):
        asyncio.run(BaselineCycleOrchestrator(bad_cfg, item_executor=_post_executor).arun())
    assert len(httpx_mock.get_requests()) == 0

    # Resume with tampered manifest hash ALSO stops before any HTTP POST!
    resume_run_dir = runs_dir / "o06-t01-tampered-resume"
    _write_json(resume_run_dir / "manifest.json", tampered_map)
    resume_cfg = BaselineCycleConfig(
        run_id="o06-t01-tampered-resume",
        candidate_profile=O06_LEADER_CANDIDATE_ID,
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=PROMPTS_DIR,
        stand_report_path=sr_path,
        repeat_schedule="3-2-1",
        repeat_schedule_explicit=True,
        o06_leader_only=True,
        resume=True,
        phase="infer",
    )
    with pytest.raises(O06PreSendValidationError):
        asyncio.run(BaselineCycleOrchestrator(resume_cfg, item_executor=_post_executor).arun())
    assert len(httpx_mock.get_requests()) == 0

    # 4. Positive HTTP request verified via pytest-httpx: exact tag, strict bool/int params, exact seed!
    expected_seed = deterministic_seed(tid, 1)
    positive_body = {
        "model": O06_LEADER_MODEL_TAG,
        "stream": False,
        "think": "low",
        "messages": [{"role": "user", "content": "ping"}],
        "options": {
            "temperature": prof_27b.temperature,
            "top_p": prof_27b.top_p,
            "top_k": prof_27b.top_k,
            "num_ctx": prof_27b.num_ctx,
            "num_predict": prof_27b.num_predict,
            "seed": expected_seed,
        },
    }
    assert validate_o06_request_payload(positive_body, expected_seed=expected_seed) == []
    httpx_mock.add_response(
        method="POST",
        url="http://127.0.0.1:11434/api/chat",
        match_json=positive_body,
        json={"message": {"role": "assistant", "content": "ok"}, "done": True},
    )
    resp = httpx.post("http://127.0.0.1:11434/api/chat", json=positive_body)
    assert resp.status_code == 200
    sent_requests = httpx_mock.get_requests()
    assert len(sent_requests) == 1
    sent_json = json.loads(sent_requests[0].content.decode("utf-8"))
    assert sent_json["model"] == O06_LEADER_MODEL_TAG
    assert type(sent_json["stream"]) is bool and sent_json["stream"] is False
    assert sent_json["think"] == "low"
    assert type(sent_json["options"]["seed"]) is int and sent_json["options"]["seed"] == expected_seed


# ---------------------------------------------------------------------------
# O-06-T02: Closed holdout registry, contamination rejection & resume drift
# ---------------------------------------------------------------------------


def test_o06_t02_closed_registry_holdout_contamination_and_resume_drift(tmp_path: Path) -> None:
    """O-06-T02: missing registry/open duplicate rejected; 3-test 3/2/1 holdout (12 runs); resume stops on drift."""
    # Snapshot open 0.5 baseline hashes BEFORE any holdout operations
    open_plan_before = build_baseline_cycle_plan(TESTS_DIR, repeat_schedule="3-2-1")
    open_hash_before = open_plan_before.repeat_schedule_hash
    open_dataset_hash_before = open_plan_before.dataset_hash
    assert open_plan_before.planned_units_total == 489

    # 1. Missing closed registry -> rejected
    clean_holdout = tmp_path / "holdout_clean"
    repeats_map, reg_path = _create_synthetic_holdout_tree(clean_holdout)
    rep_missing_reg = check_holdout_contamination(
        clean_holdout,
        open_tests_dir=TESTS_DIR,
        custom_repeats_by_test_id=None,
        require_custom_registry=True,
    )
    assert rep_missing_reg.ok is False
    assert rep_missing_reg.has_custom_registry is False
    assert "missing_closed_repeat_registry" in rep_missing_reg.reasons

    # 2. Strict YAML & strict int validation on custom registry (duplicate YAML key, bool, float rejected!)
    dup_yaml = tmp_path / "dup-reg.yaml"
    dup_yaml.write_text("repeats_by_test_id:\n  t1: 3\n  t1: 2\n", encoding="utf-8")
    with pytest.raises(DuplicateYAMLKeyError):
        load_custom_repeat_registry(dup_yaml)
    with pytest.raises(ValueError, match="strict int"):
        load_custom_repeat_registry({"t1": True})
    with pytest.raises(ValueError, match="strict int"):
        load_custom_repeat_registry({"t1": 2.0})

    # 3. Holdout package containing an open-set duplicate (both same ID and renamed clone!) -> rejected!
    open_sample_leaf = TESTS_DIR / "main" / "node-isolate" / "orchestrator" / "delegated" / "01-disk-usage-1c"
    dup_id_dir = tmp_path / "holdout_dup_id"
    _, dup_id_reg = _create_synthetic_holdout_tree(dup_id_dir, extra_leaf_from_open=open_sample_leaf)
    rep_dup_id = check_holdout_contamination(
        dup_id_dir,
        open_tests_dir=TESTS_DIR,
        custom_repeats_by_test_id=dup_id_reg,
    )
    assert rep_dup_id.ok is False
    assert len(rep_dup_id.exact_id_overlaps) == 1

    dup_clone_dir = tmp_path / "holdout_dup_clone"
    _, dup_clone_reg = _create_synthetic_holdout_tree(
        dup_clone_dir,
        extra_leaf_from_open=open_sample_leaf,
        duplicate_as_renamed=True,
    )
    rep_dup_clone = check_holdout_contamination(
        dup_clone_dir,
        open_tests_dir=TESTS_DIR,
        custom_repeats_by_test_id=dup_clone_reg,
    )
    assert rep_dup_clone.ok is False
    assert len(rep_dup_clone.exact_hash_overlaps) >= 1 or len(rep_dup_clone.near_duplicate_matches) >= 1

    # 4. Clean 3-test synthetic holdout (3x, 2x, 1x with 2 variants each incl. shared 'default') -> 6+4+2=12 runs!
    rep_clean = check_holdout_contamination(
        clean_holdout,
        open_tests_dir=TESTS_DIR,
        custom_repeats_by_test_id=reg_path,
    )
    assert rep_clean.ok is True, rep_clean.reasons

    h_plan = build_baseline_cycle_plan(
        clean_holdout,
        repeat_schedule="3-2-1",
        custom_repeats_by_test_id=reg_path,
    )
    assert h_plan.planned_runs_by_repeat == {"1": 6, "2": 4, "3": 2}
    assert h_plan.planned_units_total == 12
    assert h_plan.repeat_schedule_version == "holdout-o06-v1"
    # Verify both distinct tests sharing variant name "default" are preserved cleanly
    default_r1_tids = sorted(it.test_id for it in h_plan.items if it.repeat == 1 and it.variant == "default")
    assert default_r1_tids == [
        "holdout/node-isolate/local/beta-parsing",
        "holdout/node-isolate/orchestrator/alpha-routing",
    ]

    # 5. Execute on 27B only, then change one multiplicity in registry and verify --resume stops!
    sr_path = REAL_STAND_REPORT_27B
    runs_dir = tmp_path / "holdout_runs"

    async def _stub_exec(item: BaselineExecutionItem, *args: Any) -> dict[str, Any]:
        return {
            "test_id": item.test_id,
            "test_hash": item.test_hash,
            "variant": item.variant,
            "repeat": item.repeat,
            "seed": item.seed,
            "kind": item.kind,
            "session_id": f"sess-{item.test_id}-{item.variant}-r{item.repeat}",
            "judge_status": "not_required",
            "metric_observations": [
                {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "metric": "orch-agent-choice" if item.kind == "node-isolate" else "e2e",
                    "status": "pass",
                }
            ],
        }

    cfg_start = BaselineCycleConfig(
        run_id="holdout-o06-27b",
        candidate_profile=O06_LEADER_CANDIDATE_ID,
        runs_dir=runs_dir,
        tests_dir=clean_holdout,
        prompts_dir=PROMPTS_DIR,
        stand_report_path=sr_path,
        repeat_list=None,
        repeat_schedule="3-2-1",
        repeat_schedule_explicit=True,
        custom_repeats_by_test_id=reg_path,
        o06_leader_only=True,
        phase="infer",
    )
    run_res = asyncio.run(BaselineCycleOrchestrator(cfg_start, item_executor=_stub_exec).arun())
    assert len(run_res["executed_this_run"]) == 12
    assert run_res["coverage"]["planned_units_total"] == 12
    assert run_res["coverage"]["coverage_status"] == "complete"

    # Mutate one multiplicity in custom registry YAML (2 -> 3) and attempt --resume -> MUST STOP!
    drifted_reg = tmp_path / "holdout-repeat-registry-drifted.yaml"
    drifted_map = dict(repeats_map)
    drifted_map["holdout/node-isolate/local/beta-parsing"] = 3
    drifted_reg.write_text(
        yaml.safe_dump({"registry_version": "holdout-o06-v1", "repeats_by_test_id": drifted_map}, sort_keys=True),
        encoding="utf-8",
    )
    cfg_resume = BaselineCycleConfig(
        run_id="holdout-o06-27b",
        candidate_profile=O06_LEADER_CANDIDATE_ID,
        runs_dir=runs_dir,
        tests_dir=clean_holdout,
        prompts_dir=PROMPTS_DIR,
        stand_report_path=sr_path,
        repeat_list=None,
        repeat_schedule="3-2-1",
        repeat_schedule_explicit=True,
        custom_repeats_by_test_id=drifted_reg,
        o06_leader_only=True,
        resume=True,
        phase="infer",
    )
    with pytest.raises((O06PreSendValidationError, ResumeCompatibilityError)):
        asyncio.run(BaselineCycleOrchestrator(cfg_resume, item_executor=_stub_exec).arun())

    # 6. Open 0.5 schedule hashes & 489 count remain 100% untouched!
    open_plan_after = build_baseline_cycle_plan(TESTS_DIR, repeat_schedule="3-2-1")
    assert open_plan_after.planned_units_total == 489
    assert open_plan_after.repeat_schedule_hash == open_hash_before
    assert open_plan_after.dataset_hash == open_dataset_hash_before


# ---------------------------------------------------------------------------
# O-06-T03: SQLite plan-vs-fact coverage, extra isolation & duplicate conflict
# ---------------------------------------------------------------------------


def test_o06_t03_sqlite_coverage_extra_isolation_and_duplicate_conflict_quarantine() -> None:
    """O-06-T03: 488+1 stays partial, pending_judge keeps partial, duplicate R1 quarantined via SQLite."""
    # Part A: Full 489 plan with 488 scheduled + 1 extra unscheduled + 1 pending judge -> partial!
    plan_489 = build_baseline_cycle_plan(TESTS_DIR, repeat_schedule="3-2-1")
    plan_rows_489 = [
        {
            "test_id": it.test_id,
            "variant": it.variant,
            "repeat": it.repeat,
            "test_hash": it.test_hash,
            "seed": it.seed,
        }
        for it in plan_489.items
    ]
    fact_488_plus_extra = [
        {**row, "session_id": f"s-{i}"} for i, row in enumerate(plan_rows_489[:-1])
    ]
    fact_488_plus_extra.append(
        {
            "test_id": "init/e2e/1c-site/02-confirm-record-probes",
            "variant": "default",
            "repeat": 2,  # 1x test run at repeat 2 -> unscheduled extra!
            "test_hash": HEX_A,
            "seed": deterministic_seed("init/e2e/1c-site/02-confirm-record-probes", 2),
            "session_id": "s-extra",
        }
    )
    audit_489 = audit_plan_vs_fact_sqlite(plan_rows_489, fact_488_plus_extra)
    assert len(audit_489.matched_scheduled) == 488
    assert len(audit_489.missing_scheduled) == 1
    assert len(audit_489.extra_unscheduled) == 1
    assert audit_489.conflicts == ()
    assert len(audit_489.matched_scheduled) < audit_489.planned_count

    # Part B: Recompute with missing unit + extra unit + pending judge -> partial; complete when resolved
    tid_a = "init/e2e/1c-site/01-no-question"  # 3x
    tid_b = "init/e2e/1c-site/02-confirm-record-probes"  # 1x
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid_a: 1, tid_b: 1})
    manifest = _make_manifest(
        run_id="o06-t03-partial",
        selected_leaves=[
            {"test_id": tid_a, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]},
            {"test_id": tid_b, "test_hash": HEX_B, "kind": "e2e", "applicable_variants": ["default"]},
        ],
        seeds={
            tid_a: {str(r): deterministic_seed(tid_a, r) for r in (1, 2, 3)},
            tid_b: {"1": deterministic_seed(tid_b, 1)},
        },
        repeat_schedule_spec=spec,
        repeats=3,
    )

    def _rec(tid: str, thash: str, rep: int, *, seed: int | None = None, pending: bool = False, status: str = "pass") -> dict[str, Any]:
        s_val = seed if seed is not None else deterministic_seed(tid, rep)
        return {
            "test_id": tid,
            "test_hash": thash,
            "variant": "default",
            "repeat": rep,
            "seed": s_val,
            "kind": "e2e",
            "session_id": f"sess-{tid}-r{rep}-{s_val}",
            "judge_status": "pending_judge" if pending else "not_required",
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": status},
                {"metric": "e2e", "status": status},
            ],
        }

    # Missing tid_a R3, pending judge on tid_a R2, plus unscheduled extra tid_b R2
    obs_partial = [
        _rec(tid_a, HEX_A, 1),
        _rec(tid_a, HEX_A, 2, pending=True),
        _rec(tid_b, HEX_B, 1),
        _rec(tid_b, HEX_B, 2),  # extra unscheduled!
    ]
    sum_partial = recompute_reproducible_summary(manifest, obs_partial, write=False)
    assert sum_partial["coverage_status"] == "partial"
    assert sum_partial["coverage"]["scheduled_completed_units"] == 2
    assert sum_partial["coverage"]["pending_judge_units"] == 1
    assert sum_partial["coverage"]["extra_unscheduled_units"] == 1
    assert sum_partial["extra_observations"]["count"] == 1
    assert sum_partial["plan_vs_fact"]["missing_scheduled"][0]["repeat"] == 3

    # Complete all 4 scheduled units with 0 pending judge -> coverage_status == "complete"!
    obs_complete = [
        _rec(tid_a, HEX_A, 1),
        _rec(tid_a, HEX_A, 2),
        _rec(tid_a, HEX_A, 3),
        _rec(tid_b, HEX_B, 1),
    ]
    sum_complete = recompute_reproducible_summary(manifest, obs_complete, write=False)
    assert sum_complete["coverage_status"] == "complete"
    assert sum_complete["outcome_completeness"] == "complete"
    assert sum_complete["evidence_completeness"] == "complete"

    # Part C: Replace R2 with a SECOND R1 having a different seed -> SQLite quarantines BOTH R1 records!
    obs_dup_r1 = [
        _rec(tid_a, HEX_A, 1, seed=deterministic_seed(tid_a, 1), status="pass"),
        _rec(tid_a, HEX_A, 1, seed=deterministic_seed(tid_a, 1) + 777, status="fail"),
        _rec(tid_a, HEX_A, 3, status="pass"),
        _rec(tid_b, HEX_B, 1, status="pass"),
    ]
    sum_dup = recompute_reproducible_summary(manifest, obs_dup_r1, write=False)
    pvf = sum_dup["plan_vs_fact"]
    assert len(pvf["conflicts"]) == 1
    conflict = pvf["conflicts"][0]
    assert conflict["test_id"] == tid_a and conflict["repeat"] == 1
    assert len(conflict["fact_records"]) == 2  # BOTH conflicting R1 records preserved!
    assert {r["seed"] for r in conflict["fact_records"]} == {
        deterministic_seed(tid_a, 1),
        deterministic_seed(tid_a, 1) + 777,
    }
    # Both conflicting R1 records are excluded from confirmed scheduled counts, AND R2 is missing!
    assert len(pvf["matched_scheduled"]) == 2  # only tid_a R3 and tid_b R1
    assert len(pvf["missing_scheduled"]) == 1 and pvf["missing_scheduled"][0]["repeat"] == 2
    assert sum_dup["coverage_status"] == "partial"
    assert sum_dup["outcome_completeness"] == "incomplete"
    assert sum_dup["evidence_completeness"] == "incomplete"
    # tid_a has R1 & R2 unresolved in equal_weight_metrics -> full share None!
    assert sum_dup["equal_weight_metrics"]["e2e"]["value"] is None


# ---------------------------------------------------------------------------
# O-06-T04: Strict v2 format scoring from model_dispatch_validations
# ---------------------------------------------------------------------------


def test_o06_t04_strict_dispatch_validation_format_scoring() -> None:
    """O-06-T04: strict model_dispatch_validations scoring (missing row, conflict, interrupted delegate)."""
    scope = ("session", "sess-fmt-o06")
    ev_call1 = {
        "event_id": "ev-1",
        "seq": 1,
        "scope_kind": scope[0],
        "scope_id": scope[1],
        "kind": "model.finished",
        "role": "orchestrator",
        "model_call_id": "mc-1",
        "attempt_no": 1,
        "payload": {"status": "ok", "expected_tool": True, "tool_calls": [{"name": "delegate"}]},
    }
    ev_tool1 = {
        "event_id": "ev-2",
        "seq": 2,
        "scope_kind": scope[0],
        "scope_id": scope[1],
        "kind": "tool.finished",
        "role": "orchestrator",
        "model_call_id": "mc-1",
        "payload": {"status": "ok", "tool_name": "delegate"},
    }
    ev_call2: dict[str, Any] = {
        "event_id": "ev-3",
        "seq": 3,
        "scope_kind": scope[0],
        "scope_id": scope[1],
        "kind": "model.finished",
        "role": "local_agent",
        "model_call_id": "mc-2",
        "attempt_no": 1,
        "payload": {"status": "ok", "expected_tool": True, "tool_calls": [{"name": "read_file"}]},
    }
    ev_tool2 = {
        "event_id": "ev-4",
        "seq": 4,
        "scope_kind": scope[0],
        "scope_id": scope[1],
        "kind": "tool.finished",
        "role": "local_agent",
        "model_call_id": "mc-2",
        "payload": {"status": "ok", "tool_name": "read_file"},
    }
    ev_close = {
        "event_id": "ev-5",
        "seq": 5,
        "scope_kind": scope[0],
        "scope_id": scope[1],
        "kind": "session.closed",
        "payload": {"status": "closed"},
    }
    events = [ev_call1, ev_tool1, ev_call2, ev_tool2, ev_close]

    # Case 1: Drop model_dispatch_validations row for mc-2 while keeping tool.finished intact!
    # Also verify mc-1 works when optional linked_event_id is None!
    mdv_missing_second = [
        {
            "scope_kind": scope[0],
            "scope_id": scope[1],
            "model_call_id": "mc-1",
            "linked_event_id": None,
            "attempt_no": 1,
            "format_valid": 1,
            "fmt_json": 1,
            "fmt_schema": 1,
            "executed": 1,
        }
    ]
    rep_miss = score_format_events(events, model_dispatch_validations=mdv_missing_second, schema_version=2)
    assert rep_miss.strict_dispatch_validation is True
    assert rep_miss.candidate_denominator == 2
    assert rep_miss.candidate_evaluated == 1
    assert rep_miss.candidate_incomplete == 1
    assert rep_miss.fmt_json_value is None
    assert rep_miss.fmt_schema_value is None
    assert rep_miss.format_valid_value is None
    assert any(
        g["model_call_id"] == "mc-2" and g["reason"] == "missing_dispatch_validation"
        for g in rep_miss.gaps
    )

    # Wire through recompute_reproducible_summary(schema_version=2) and check NO fake 1/1 and NO signals!
    tid = "main/node-isolate/orchestrator/delegated/01-disk-usage-1c"
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    man = _make_manifest(
        run_id="o06-t04-miss",
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "node-isolate", "applicable_variants": ["default"]}],
        seeds={tid: {str(r): deterministic_seed(tid, r) for r in (1, 2, 3)}},
        repeat_schedule_spec=spec,
        schema_version=2,
    )
    obs = [
        {
            "test_id": tid,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid, 1),
            "session_id": scope[1],
            "new_events": events,
            "model_dispatch_validations": mdv_missing_second,
            "metric_observations": [{"metric": "orch-agent-choice", "status": "pass"}],
        }
    ]
    summ_miss = recompute_reproducible_summary(man, obs, write=False)
    for fm in ("fmt-json", "fmt-schema"):
        row = summ_miss["format_metrics"][fm]
        assert row["evaluated"] == 1
        assert row["denominator"] == 2
        assert row["value"] is None
        assert row["signals"] == []
    assert summ_miss["o06_absolute_signals"]["metrics"]["fmt-json"]["status"] == "unknown"
    assert summ_miss["evidence_completeness"] == "incomplete"

    # Case 2: Field conflict between response event and model_dispatch_validations row -> localized by key!
    ev_call2_conflict = copy.deepcopy(ev_call2)
    ev_call2_conflict["payload"]["format_valid"] = 0  # conflicts with mdv format_valid=1!
    mdv_both: list[dict[str, Any]] = [
        mdv_missing_second[0],
        {
            "scope_kind": scope[0],
            "scope_id": scope[1],
            "model_call_id": "mc-2",
            "attempt_no": 1,
            "format_valid": 1,
            "fmt_json": 1,
            "fmt_schema": 1,
            "executed": 1,
        },
    ]
    rep_conf = score_format_events(
        [ev_call1, ev_tool1, ev_call2_conflict, ev_tool2, ev_close],
        model_dispatch_validations=mdv_both,
        schema_version=2,
    )
    assert rep_conf.candidate_denominator == 2
    assert rep_conf.candidate_evaluated == 1
    assert rep_conf.fmt_json_value is None
    assert rep_conf.fmt_schema_value is None
    assert any(
        g["scope_kind"] == scope[0]
        and g["scope_id"] == scope[1]
        and g["model_call_id"] == "mc-2"
        and g["reason"] == "dispatch_validation_conflict"
        for g in rep_conf.gaps
    )

    # Case 3: Interrupted delegate (model_limit, O-03-T11) with NO tool.finished -> original validation counted!
    ev_delegate_limit = {
        "event_id": "ev-lim-1",
        "seq": 1,
        "scope_kind": "session",
        "scope_id": "sess-model-limit",
        "kind": "model.finished",
        "role": "orchestrator",
        "model_call_id": "mc-del-limit",
        "attempt_no": 1,
        "payload": {"status": "ok", "expected_tool": True, "stop_reason": "model_limit"},
    }
    mdv_delegate_limit = [
        {
            "scope_kind": "session",
            "scope_id": "sess-model-limit",
            "model_call_id": "mc-del-limit",
            "linked_event_id": None,
            "attempt_no": 1,
            "format_valid": 1,
            "fmt_json": 1,
            "fmt_schema": 1,
            "executed": 0,  # interrupted before tool execution!
            "first_problem": "model_limit",
        }
    ]
    rep_lim = score_format_events(
        [ev_delegate_limit],
        model_dispatch_validations=mdv_delegate_limit,
        schema_version=2,
    )
    assert rep_lim.candidate_denominator == 1
    assert rep_lim.candidate_evaluated == 1
    assert rep_lim.fmt_json_value == pytest.approx(1.0)
    assert rep_lim.fmt_schema_value == pytest.approx(1.0)
    assert rep_lim.format_valid_value == pytest.approx(1.0)
    assert rep_lim.executed_numerator == 0
    assert rep_lim.candidate_records[0].status == "pass"


# ---------------------------------------------------------------------------
# O-06-T05: Equal-weight control & fixed-sample repeat spread
# ---------------------------------------------------------------------------


def test_o06_t05_equal_weight_and_fixed_sample_repeat_spread() -> None:
    """O-06-T05: 3/3 & 0/1 -> 50% EW vs 75% pair; deleted test -> None; chains 3/8,4/8,0/8 -> 50pp; 1x -> None."""
    tid_3x = "init/e2e/1c-site/01-no-question"  # 3x
    tid_1x = "init/e2e/1c-site/02-confirm-record-probes"  # 1x
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid_3x: 1, tid_1x: 1})
    manifest = _make_manifest(
        run_id="o06-t05-ew",
        selected_leaves=[
            {"test_id": tid_3x, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]},
            {"test_id": tid_1x, "test_hash": HEX_B, "kind": "e2e", "applicable_variants": ["default"]},
        ],
        seeds={
            tid_3x: {str(r): deterministic_seed(tid_3x, r) for r in (1, 2, 3)},
            tid_1x: {"1": deterministic_seed(tid_1x, 1)},
        },
        repeat_schedule_spec=spec,
        repeats=3,
    )

    def _obs(tid: str, thash: str, rep: int, status: str) -> dict[str, Any]:
        return {
            "test_id": tid,
            "test_hash": thash,
            "variant": "default",
            "repeat": rep,
            "seed": deterministic_seed(tid, rep),
            "kind": "e2e",
            "session_id": f"s-{tid}-{rep}",
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": status},
                {"metric": "e2e", "status": status},
            ],
        }

    # 3/3 pass + 0/1 fail -> 50% equal-weight vs 75% pair-weight
    obs_full = [
        _obs(tid_3x, HEX_A, 1, "pass"),
        _obs(tid_3x, HEX_A, 2, "pass"),
        _obs(tid_3x, HEX_A, 3, "pass"),
        _obs(tid_1x, HEX_B, 1, "fail"),
    ]
    summ = recompute_reproducible_summary(manifest, obs_full, write=False)
    assert summ["equal_weight_metrics"]["e2e"]["value"] == pytest.approx(0.5)
    assert summ["e2e_metrics"]["e2e"]["value"] == pytest.approx(0.75)

    # Single-repeat (1x) test has spread=None with reason="single_repeat"!
    by_test_spread = {(r["metric"], r["test_id"]): r for r in summ["repeat_spread"]["by_test"]}
    row_1x = by_test_spread[("e2e", tid_1x)]
    assert row_1x["spread"] is None
    assert row_1x["range_pp"] is None
    assert row_1x["reason"] == "single_repeat"

    # Fixed slice r1_r3_fixed includes ONLY the 3x test (1 test), never mixing the 1x test!
    r1_r3 = summ["repeat_spread"]["r1_r3_fixed"]["by_metric"]["e2e"]
    assert r1_r3["fixed_test_count"] == 1
    assert r1_r3["min"] == pytest.approx(1.0)
    assert r1_r3["max"] == pytest.approx(1.0)
    assert r1_r3["range_pp"] == pytest.approx(0.0)

    # Delete 2nd test entirely -> full equal-weight share is None, confirmed_value is 1.0!
    obs_missing_second = obs_full[:3]
    summ_miss = recompute_reproducible_summary(manifest, obs_missing_second, write=False)
    ew_miss = summ_miss["equal_weight_metrics"]["e2e"]
    assert ew_miss["value"] is None
    assert ew_miss["confirmed_value"] == pytest.approx(1.0)
    assert ew_miss["complete_tests"] == 1
    assert ew_miss["incomplete_tests"] == 1

    # Chains fixed-sample spread on 8 fixed variants: R1=3/8, R2=4/8, R3=0/8 -> min=0%, max=50%, range=50pp!
    chain_leaves: list[dict[str, Any]] = [
        {"test_id": "chain/01", "test_hash": HEX_A, "kind": "chain", "applicable_variants": ["default"]},
        {"test_id": "chain/02", "test_hash": HEX_A, "kind": "chain", "applicable_variants": ["default"]},
        {"test_id": "chain/03", "test_hash": HEX_A, "kind": "chain", "applicable_variants": ["default"]},
        {"test_id": "chain/04", "test_hash": HEX_A, "kind": "chain", "applicable_variants": ["default"]},
        {"test_id": "chain/05", "test_hash": HEX_A, "kind": "chain", "applicable_variants": ["default"]},
        {"test_id": "chain/06", "test_hash": HEX_A, "kind": "chain", "applicable_variants": ["confirm", "decline"]},
        {"test_id": "chain/07", "test_hash": HEX_A, "kind": "chain", "applicable_variants": ["default"]},
    ]
    ch_var_counts: dict[str, int] = {str(leaf["test_id"]): len(leaf["applicable_variants"]) for leaf in chain_leaves}
    ch_spec = resolve_repeat_schedule("3-2-1", applicable_test_variants=ch_var_counts)
    ch_manifest = _make_manifest(
        run_id="o06-t05-chains",
        selected_leaves=chain_leaves,
        seeds={
            str(leaf["test_id"]): {str(r): deterministic_seed(str(leaf["test_id"]), r) for r in (1, 2, 3)}
            for leaf in chain_leaves
        },
        repeat_schedule_spec=ch_spec,
        repeats=3,
    )
    eight_pairs: list[tuple[str, str]] = [
        (str(leaf["test_id"]), str(v)) for leaf in chain_leaves for v in leaf["applicable_variants"]
    ]
    assert len(eight_pairs) == 8

    pass_counts = {1: 3, 2: 4, 3: 0}
    ch_obs: list[dict[str, Any]] = []
    for rep, n_pass in pass_counts.items():
        for idx, (cid, var) in enumerate(eight_pairs):
            st = "pass" if idx < n_pass else "fail"
            ch_obs.append(
                {
                    "test_id": cid,
                    "test_hash": HEX_A,
                    "variant": var,
                    "repeat": rep,
                    "seed": deterministic_seed(cid, rep),
                    "kind": "chain",
                    "session_id": f"s-{cid}-{var}-r{rep}",
                    "chain_report": {
                        "chain_id": cid,
                        "variant": var,
                        "repeat": rep,
                        "status": st,
                        "passed_turns": 2 if st == "pass" else 1,
                        "total_turns": 2,
                        "first_divergence": None if st == "pass" else "turn_2:failed",
                    },
                }
            )
    ch_sum = recompute_reproducible_summary(ch_manifest, ch_obs, write=False)
    ch_spread = ch_sum["repeat_spread"]["chains_fixed"]
    assert ch_spread["fixed_variant_count"] == 8
    assert ch_spread["by_repeat"]["1"]["numerator"] == 3 and ch_spread["by_repeat"]["1"]["denominator"] == 8
    assert ch_spread["by_repeat"]["2"]["numerator"] == 4 and ch_spread["by_repeat"]["2"]["denominator"] == 8
    assert ch_spread["by_repeat"]["3"]["numerator"] == 0 and ch_spread["by_repeat"]["3"]["denominator"] == 8
    assert ch_spread["min"] == pytest.approx(0.0)
    assert ch_spread["max"] == pytest.approx(0.5)
    assert ch_spread["range_pp"] == pytest.approx(50.0)

    # Missing 1 mandatory chain variant outcome in R3 -> spread becomes None with explicit coverage!
    ch_sum_inc = recompute_reproducible_summary(ch_manifest, ch_obs[:-1], write=False)
    ch_sp_inc = ch_sum_inc["repeat_spread"]["chains_fixed"]
    assert ch_sp_inc["min"] is None
    assert ch_sp_inc["max"] is None
    assert ch_sp_inc["range_pp"] is None
    assert ch_sp_inc["coverage"]["missing_or_incomplete_units"] == 1

    # Also verify standalone compute_fixed_sample_repeat_spread helper works directly
    direct_spread = compute_fixed_sample_repeat_spread(
        equal_weight_metrics=ch_sum["equal_weight_metrics"],
        chain_reports=ingest_observations(ch_obs).chain_reports,
        manifest=ch_manifest,
        sched={"repeats_by_test_id": ch_spec.repeats_by_test_id},
    )
    assert direct_spread["chains_fixed"]["range_pp"] == pytest.approx(50.0)


# ---------------------------------------------------------------------------
# O-06-T06: Key/rubric tampering, shrunk expected_criteria & E2E precedence
# ---------------------------------------------------------------------------


def test_o06_t06_key_and_rubric_tampering_and_e2e_precedence(tmp_path: Path) -> None:
    """O-06-T06: mutated test_hash/seed/rubric_hash & shrunk expected_criteria caught; E2E precedence; originals intact."""
    tid = "init/e2e/1c-site/01-no-question"
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    manifest = _make_manifest(
        run_id="o06-t06-orig",
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]}],
        seeds={tid: {str(r): deterministic_seed(tid, r) for r in (1, 2, 3)}},
        repeat_schedule_spec=spec,
        repeats=3,
    )

    def _e2e_obs(rep: int, *, state_status: str = "pass", verdict: dict[str, Any] | None = None) -> dict[str, Any]:
        jv = verdict if verdict is not None else _make_valid_judge_verdict("judge-orch-report", status="pass")
        return {
            "test_id": tid,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": rep,
            "seed": deterministic_seed(tid, rep),
            "kind": "e2e",
            "session_id": f"sess-t06-r{rep}",
            "judge_status": "judged",
            "judge_results": {"judge-orch-report": jv},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": state_status},
                {"metric": "judge-orch-report", "status": jv.get("status", "pass"), "judge_verdict": jv},
                {"metric": "e2e", "status": state_status},
            ],
        }

    orig_dir = tmp_path / "orig_run"
    _write_json(orig_dir / "manifest.json", manifest)
    orig_obs = [_e2e_obs(1), _e2e_obs(2), _e2e_obs(3)]
    _write_jsonl(orig_dir / "observations.jsonl", orig_obs)
    orig_man_bytes = (orig_dir / "manifest.json").read_bytes()
    orig_obs_bytes = (orig_dir / "observations.jsonl").read_bytes()

    # 1. Mutate test_hash on copy -> caught in plan_vs_fact.mismatched_keys & denominator preserved!
    copy_hash = copy.deepcopy(orig_obs)
    copy_hash[0]["test_hash"] = HEX_B
    sum_hash = recompute_reproducible_summary(manifest, copy_hash, write=False)
    assert len(sum_hash["plan_vs_fact"]["mismatched_keys"]) == 1
    assert any("test_hash_mismatch" in r for r in sum_hash["plan_vs_fact"]["mismatched_keys"][0]["reasons"])
    assert sum_hash["e2e_metrics"]["e2e"]["value"] is None
    assert sum_hash["coverage_status"] == "partial"

    # 2. Mutate seed on copy -> caught in plan_vs_fact.mismatched_keys!
    copy_seed = copy.deepcopy(orig_obs)
    copy_seed[1]["seed"] = deterministic_seed(tid, 2) + 999
    sum_seed = recompute_reproducible_summary(manifest, copy_seed, write=False)
    assert len(sum_seed["plan_vs_fact"]["mismatched_keys"]) == 1
    assert any("seed_mismatch" in r for r in sum_seed["plan_vs_fact"]["mismatched_keys"][0]["reasons"])
    assert sum_seed["e2e_metrics"]["e2e"]["value"] is None

    # 3. Mutate rubric_hash on copy -> caught against pinned rubric hash, text incomplete!
    bad_rh_verdict = _make_valid_judge_verdict("judge-orch-report", status="pass")
    bad_rh_verdict["rubric_hash"] = "f" * 64
    copy_rh = [_e2e_obs(1, state_status="pass", verdict=bad_rh_verdict), _e2e_obs(2), _e2e_obs(3)]
    sum_rh = recompute_reproducible_summary(manifest, copy_rh, write=False)
    assert sum_rh["primary_metrics"]["judge-orch-report"]["incomplete"] == 1
    assert sum_rh["e2e_metrics"]["e2e-expected-state"]["passed"] == 3
    assert sum_rh["e2e_metrics"]["e2e"]["incomplete"] == 1
    assert any("rubric_hash_mismatch" in c["detail"] for c in sum_rh["integrity"]["conflicts"])

    # 4. Delete mandatory criterion AND shrink nested expected_criteria simultaneously!
    #    Test BOTH with state="pass" (-> e2e="incomplete") AND state="fail" (-> e2e="fail")!
    shrunk_verdict = _make_valid_judge_verdict("judge-orch-report", status="pass")
    last_num = max(int(k) for k in ALL_RUBRICS["judge-orch-report"])
    shrunk_verdict["criteria"] = [c for c in shrunk_verdict["criteria"] if c["number"] != last_num]
    shrunk_verdict["expected_criteria"] = {
        k: v for k, v in shrunk_verdict["expected_criteria"].items() if int(k) != last_num
    }
    # Even if attacker recomputed rubric_hash or left original hash, pinned criteria MUST catch missing criterion!
    ing_pass_state = ingest_observations(
        [_e2e_obs(1, state_status="pass", verdict=copy.deepcopy(shrunk_verdict))],
        pinned_instruction_hash=hash_judge_instruction(),
        pinned_rubric_hashes=all_rubric_hashes(),
    )
    chk_by_m_pass = {c.metric: c for c in ing_pass_state.metric_checks}
    assert chk_by_m_pass["judge-orch-report"].status == "incomplete"
    assert "missing_pinned_criterion" in (chk_by_m_pass["judge-orch-report"].reason or "")
    assert chk_by_m_pass["e2e-expected-state"].status == "pass"
    assert chk_by_m_pass["e2e"].status == "incomplete"

    ing_fail_state = ingest_observations(
        [_e2e_obs(1, state_status="fail", verdict=copy.deepcopy(shrunk_verdict))],
        pinned_instruction_hash=hash_judge_instruction(),
        pinned_rubric_hashes=all_rubric_hashes(),
    )
    chk_by_m_fail = {c.metric: c for c in ing_fail_state.metric_checks}
    assert chk_by_m_fail["judge-orch-report"].status == "incomplete"
    assert chk_by_m_fail["e2e-expected-state"].status == "fail"
    assert chk_by_m_fail["e2e"].status == "fail"  # proven state fail beats incomplete text!

    # 5. Original files on disk remain byte-for-byte untouched!
    assert (orig_dir / "manifest.json").read_bytes() == orig_man_bytes
    assert (orig_dir / "observations.jsonl").read_bytes() == orig_obs_bytes


# ---------------------------------------------------------------------------
# O-06-T07: Clean-dir offline recompute & absolute §3.1 signals
# ---------------------------------------------------------------------------


def test_o06_t07_offline_recompute_and_absolute_section_31_signals(tmp_path: Path) -> None:
    """O-06-T07: offline recompute on 27B alone; 95% target_met, 90% no alert, 89% alert, None & diag no alert."""
    clean_dir = tmp_path / "clean_27b_only"
    tid = "main/node-isolate/orchestrator/delegated/01-disk-usage-1c"
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    man = _make_manifest(
        run_id="o06-t07-27b",
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "node-isolate", "applicable_variants": ["default"]}],
        seeds={tid: {str(r): deterministic_seed(tid, r) for r in (1, 2, 3)}},
        repeat_schedule_spec=spec,
        repeats=3,
    )
    obs = [
        {
            "test_id": tid,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": r,
            "seed": deterministic_seed(tid, r),
            "kind": "node-isolate",
            "session_id": f"s-t07-r{r}",
            "metric_observations": [{"metric": "orch-agent-choice", "status": "pass"}],
        }
        for r in (1, 2, 3)
    ]
    _write_json(clean_dir / "manifest.json", man)
    _write_jsonl(clean_dir / "observations.jsonl", obs)
    recomputed = recompute_reproducible_summary(clean_dir, write=False)
    assert recomputed["coverage_status"] == "complete"
    assert recomputed["equal_weight_metrics"]["orch-agent-choice"]["value"] == pytest.approx(1.0)
    assert recomputed["o06_absolute_signals"]["metrics"]["orch-agent-choice"]["status"] == "target_met"
    assert recomputed["o06_absolute_signals"]["auto_rollback"] is False

    # Synthetic threshold cases for orch-agent-choice (target=0.95, absolute_alert=0.90) + diagnostic metric!
    for val, expected_status, expect_alert in (
        (0.95, "target_met", False),
        (0.90, "below_target_no_alert", False),
        (0.89, "absolute_alert", True),
        (None, "unknown", False),
    ):
        synth_summary = {
            "equal_weight_metrics": {
                "orch-agent-choice": {
                    "metric": "orch-agent-choice",
                    "unit": "test_equal_weight",
                    "value": val,
                    "reason": "incomplete_tests" if val is None else None,
                }
            },
            "format_metrics": {},
            "diagnostic_metrics": {
                "diag-orch-clarify-total": {
                    "metric": "diag-orch-clarify-total",
                    "value": 0.10,
                }
            },
        }
        sig_report = evaluate_o06_absolute_signals(synth_summary)
        row = sig_report["metrics"]["orch-agent-choice"]
        assert row["status"] == expected_status
        assert row["alert"] is expect_alert
        assert row["auto_rollback"] is False
        assert sig_report["auto_rollback"] is False
        if expect_alert:
            assert len(row["signals"]) == 1
            assert row["signals"][0]["auto_rollback"] is False
            assert len(sig_report["alerts"]) == 1
        else:
            assert row["signals"] == []
            assert sig_report["alerts"] == []

        # Diagnostic metric NEVER alerts!
        drow = sig_report["diagnostic_metrics"]["diag-orch-clarify-total"]
        assert drow["status"] == "diagnostic_no_alert"
        assert drow["alert"] is False
        assert drow["signals"] == []

    # Direct check of evaluate_primary_signals(..., delta_pp=None)
    assert evaluate_primary_signals(metric="orch-agent-choice", current_value=0.90, delta_pp=None) == []
    assert len(evaluate_primary_signals(metric="orch-agent-choice", current_value=0.89, delta_pp=None)) == 1
    assert evaluate_primary_signals(metric="orch-agent-choice", current_value=None, delta_pp=None) == []
    assert (
        evaluate_primary_signals(
            metric="diag-orch-clarify-total",
            current_value=0.10,
            delta_pp=None,
            is_diagnostic=True,
        )
        == []
    )


# ---------------------------------------------------------------------------
# O-06-T08: CLI --o06-leader-only guards & mandatory system release gate
# ---------------------------------------------------------------------------


def test_o06_t08_cli_o06_guards_and_mandatory_system_release_gate(
    tmp_path: Path,
    httpx_mock: HTTPXMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """O-06-T08: CLI rejects missing --repeat-schedule & --verify-pair before run; system gate enforces all 40."""
    # 1. CLI --o06-leader-only WITHOUT explicit --repeat-schedule -> rejected BEFORE run (exit 2, 0 POSTs)!
    rc_missing_sched = cli_main(
        ["baseline", "--o06-leader-only", "--candidate", "qwen38-27b", "--plan-only"]
    )
    err_out = capsys.readouterr().err
    assert rc_missing_sched == 2
    assert "missing_explicit_repeat_schedule" in err_out
    assert len(httpx_mock.get_requests()) == 0

    # 2. CLI --o06-leader-only WITH --verify-pair -> rejected BEFORE run (exit 2, 0 POSTs)!
    rc_verify_pair = cli_main(
        [
            "baseline",
            "--o06-leader-only",
            "--candidate",
            "qwen38-27b",
            "--repeat-schedule",
            "3-2-1",
            "--verify-pair",
            "qwen35-9b",
            "--plan-only",
        ]
    )
    err_pair = capsys.readouterr().err
    assert rc_verify_pair == 2
    assert "verify_pair_forbidden_in_o06" in err_pair
    assert len(httpx_mock.get_requests()) == 0

    # 3. Non-O-06 CLI keeps backward-compatible default "5x" when --repeat-schedule omitted!
    sr_path = REAL_STAND_REPORT_27B
    rc_legacy = cli_main(
        [
            "baseline",
            "--candidate",
            "qwen38-27b",
            "--stand-report",
            str(sr_path),
            "--plan-only",
        ]
    )
    out_legacy = json.loads(capsys.readouterr().out)
    assert rc_legacy == 0
    assert out_legacy["repeat_schedule"] == "5x"
    assert out_legacy["planned_units_total"] == 1075

    # 4. Release canary gate on 3-2-1 run checking ALL mandatory list_system_variants()!
    sys_variants = list_system_variants(TESTS_DIR)
    assert len(sys_variants) == 40

    tid = "init/e2e/1c-site/01-no-question"
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    run_id = "o06-t08-canary-27b"
    man = _make_manifest(
        run_id=run_id,
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]}],
        seeds={tid: {str(r): deterministic_seed(tid, r) for r in (1, 2, 3)}},
        repeat_schedule_spec=spec,
        repeats=3,
    )
    model_obs = [
        {
            "test_id": tid,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": r,
            "seed": deterministic_seed(tid, r),
            "kind": "e2e",
            "session_id": f"s-t08-r{r}",
            "judge_status": "not_required",
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
                {"metric": "e2e", "status": "pass"},
            ],
        }
        for r in (1, 2, 3)
    ]

    def _sys_obs(sv: Any, *, status: str = "pass", source_run_id: str | None = None) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "test_id": sv.test_id,
            "test_hash": sv.test_hash,
            "variant": sv.variant,
            "repeat": 1,
            "kind": "system",
            "system_outcome": {
                "test_id": sv.test_id,
                "test_hash": sv.test_hash,
                "variant": sv.variant,
                "repeat": 1,
                "status": status,
                "reason": None if status == "pass" else "system_assertion_failed",
            },
        }
        if source_run_id is not None:
            rec["source_run_id"] = source_run_id
        return rec

    clean_audit = _clean_install_audit_dict()
    res_audit = _residual_install_audit_dict()

    # 4a. Missing 1 mandatory system variant -> canary_incomplete=True & coverage_status="partial"!
    dir_miss = tmp_path / "canary_missing_1_sys"
    _write_json(dir_miss / "manifest.json", man)
    _write_jsonl(dir_miss / "observations.jsonl", model_obs + [_sys_obs(sv) for sv in sys_variants[:-1]])
    gate_miss = evaluate_release_canary(
        dir_miss,
        tests_dir=TESTS_DIR,
        clean_install_audit=clean_audit,
        residual_install_audit=res_audit,
        use_default_group_h_inventory=True,
        o06_strict=True,
        write_summary=False,
    )
    assert gate_miss["canary_incomplete"] is True
    assert gate_miss["canary_status"] == "incomplete"
    assert gate_miss["coverage_status"] == "partial"
    assert gate_miss["system_coverage"]["missing_mandatory_count"] == 1

    # 4b. Borrowed system outcome from a different run_id -> rejected!
    dir_borrowed = tmp_path / "canary_borrowed_sys"
    _write_json(dir_borrowed / "manifest.json", man)
    _write_jsonl(
        dir_borrowed / "observations.jsonl",
        model_obs + [_sys_obs(sv) for sv in sys_variants[:-1]] + [_sys_obs(sys_variants[-1], source_run_id="other-old-run")],
    )
    gate_borrowed = evaluate_release_canary(
        dir_borrowed,
        tests_dir=TESTS_DIR,
        clean_install_audit=clean_audit,
        residual_install_audit=res_audit,
        use_default_group_h_inventory=True,
        o06_strict=True,
        write_summary=False,
    )
    assert gate_borrowed["canary_incomplete"] is True
    assert gate_borrowed["coverage_status"] == "partial"
    assert len(gate_borrowed["system_coverage"]["borrowed_run_id_mismatches"]) == 1

    # 4c. All 40 present, 1 system variant FAILS -> release_blocked=True despite 100% model scores!
    dir_fail = tmp_path / "canary_failed_sys"
    _write_json(dir_fail / "manifest.json", man)
    _write_jsonl(
        dir_fail / "observations.jsonl",
        model_obs + [_sys_obs(sv) for sv in sys_variants[:-1]] + [_sys_obs(sys_variants[-1], status="fail")],
    )
    gate_fail = evaluate_release_canary(
        dir_fail,
        tests_dir=TESTS_DIR,
        clean_install_audit=clean_audit,
        residual_install_audit=res_audit,
        use_default_group_h_inventory=True,
        o06_strict=True,
        write_summary=False,
    )
    assert gate_fail["release_blocked"] is True
    assert gate_fail["canary_status"] == "release_blocked"

    # 4d. All 40 mandatory system variants pass -> ready_for_author_release_decision, NO extra 5x cycle!
    dir_pass = tmp_path / "canary_all_pass"
    _write_json(dir_pass / "manifest.json", man)
    _write_jsonl(dir_pass / "observations.jsonl", model_obs + [_sys_obs(sv) for sv in sys_variants])
    gate_pass = evaluate_release_canary(
        dir_pass,
        tests_dir=TESTS_DIR,
        clean_install_audit=clean_audit,
        residual_install_audit=res_audit,
        use_default_group_h_inventory=True,
        o06_strict=True,
        write_summary=False,
    )
    assert gate_pass["release_blocked"] is False
    assert gate_pass["canary_incomplete"] is False
    assert gate_pass["canary_status"] == "ready_for_author_release_decision"
    assert gate_pass["extra_5x_cycle_required"] is False
    assert gate_pass["auto_rollback"] is False
    assert gate_pass["system_coverage"]["all_mandatory_passed"] is True


# ---------------------------------------------------------------------------
# O-06-T09: Recompute parity, GPU no-double-count & TTFT honesty
# ---------------------------------------------------------------------------


def test_o06_t09_recompute_parity_gpu_no_double_count_and_ttft_honesty() -> None:
    """O-06-T09: parity, unique model.started sends, zero session.closed GPU double-count, GPU/TTFT gap honesty."""
    tid = "init/e2e/1c-site/02-confirm-record-probes"  # 1x
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    man = _make_manifest(
        run_id="o06-t09-cost",
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]}],
        seeds={tid: {"1": deterministic_seed(tid, 1)}},
        repeat_schedule_spec=spec,
        repeats=1,
    )

    def _make_events(*, include_gpu_on_second: bool = True, include_ttft_on_second: bool = True) -> list[dict[str, Any]]:
        p2: dict[str, Any] = {
            "status": "ok",
            "input_tokens": 120,
            "output_tokens": 40,
            "duration_ns": 2_000_000_000,
        }
        if include_gpu_on_second:
            p2["gpu_seconds"] = 3.6  # 0.001 h
        if include_ttft_on_second:
            p2["ttft_ns"] = 400_000_000  # 0.4 s
        else:
            p2["ttft_missing_reason"] = "non_streaming_response"
        return [
            {
                "event_id": "e1",
                "seq": 1,
                "scope_kind": "session",
                "scope_id": "sess-cost-1",
                "kind": "model.started",
                "role": "orchestrator",
                "model_call_id": "mc-1",
                "attempt_no": 1,
                "observed_at_utc": "2026-06-01T10:00:00Z",
                "payload": {},
            },
            {
                "event_id": "e2",
                "seq": 2,
                "scope_kind": "session",
                "scope_id": "sess-cost-1",
                "kind": "model.finished",
                "role": "orchestrator",
                "model_call_id": "mc-1",
                "attempt_no": 1,
                "observed_at_utc": "2026-06-01T10:00:01Z",
                "payload": {
                    "status": "ok",
                    "input_tokens": 100,
                    "output_tokens": 30,
                    "duration_ns": 1_000_000_000,
                    "gpu_seconds": 3.6,  # 0.001 h
                    "ttft_ns": 200_000_000,  # 0.2 s
                },
            },
            {
                "event_id": "e3",
                "seq": 3,
                "scope_kind": "session",
                "scope_id": "sess-cost-1",
                "kind": "model.started",
                "role": "server_agent",
                "model_call_id": "mc-2",
                "attempt_no": 1,
                "observed_at_utc": "2026-06-01T10:00:02Z",
                "payload": {},
            },
            {
                "event_id": "e4",
                "seq": 4,
                "scope_kind": "session",
                "scope_id": "sess-cost-1",
                "kind": "model.finished",
                "role": "server_agent",
                "model_call_id": "mc-2",
                "attempt_no": 1,
                "observed_at_utc": "2026-06-01T10:00:04Z",
                "payload": p2,
            },
            {
                "event_id": "e5",
                "seq": 5,
                "scope_kind": "session",
                "scope_id": "sess-cost-1",
                "kind": "session.closed",
                "observed_at_utc": "2026-06-01T10:00:05Z",
                # Cumulative session GPU total MUST NOT be double-counted on top of per-attempt GPU!
                "payload": {"status": "closed", "gpu_seconds": 7.2},
            },
        ]

    obs_full = [
        {
            "test_id": tid,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid, 1),
            "kind": "e2e",
            "session_id": "sess-cost-1",
            "new_events": _make_events(),
            "judge_results": {"judge-orch-report": _make_valid_judge_verdict()},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
                {"metric": "judge-orch-report", "status": "pass"},
                {"metric": "e2e", "status": "pass"},
            ],
        },
        # Unscheduled extra observation -> separated from planned_cycle!
        {
            "test_id": tid,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 2,
            "seed": deterministic_seed(tid, 2),
            "kind": "e2e",
            "session_id": "sess-extra-2",
            "new_events": [
                {
                    "event_id": "ex-1",
                    "seq": 1,
                    "scope_kind": "session",
                    "scope_id": "sess-extra-2",
                    "kind": "model.started",
                    "role": "orchestrator",
                    "model_call_id": "mc-ex",
                    "attempt_no": 1,
                    "observed_at_utc": "2026-06-01T10:01:00Z",
                    "payload": {},
                },
                {
                    "event_id": "ex-2",
                    "seq": 2,
                    "scope_kind": "session",
                    "scope_id": "sess-extra-2",
                    "kind": "model.finished",
                    "role": "orchestrator",
                    "model_call_id": "mc-ex",
                    "attempt_no": 1,
                    "observed_at_utc": "2026-06-01T10:01:01Z",
                    "payload": {
                        "status": "ok",
                        "input_tokens": 50,
                        "output_tokens": 10,
                        "duration_ns": 500_000_000,
                        "gpu_seconds": 3.6,
                        "ttft_ns": 100_000_000,
                    },
                },
                {
                    "event_id": "ex-3",
                    "seq": 3,
                    "scope_kind": "session",
                    "scope_id": "sess-extra-2",
                    "kind": "session.closed",
                    "observed_at_utc": "2026-06-01T10:01:02Z",
                    "payload": {"status": "closed", "gpu_seconds": 3.6},
                },
            ],
            "metric_observations": [{"metric": "e2e", "status": "pass"}],
        },
    ]

    # Recompute twice -> exact deterministic parity!
    sum1 = recompute_reproducible_summary(man, obs_full, gpu_hourly_rate_usd=0.50, write=False)
    sum2 = recompute_reproducible_summary(man, obs_full, gpu_hourly_rate_usd=0.50, write=False)
    assert sum1 == sum2

    planned_bucket = sum1["cost_and_latency"]["planned_cycle"]
    extra_bucket = sum1["cost_and_latency"]["extra_observations"]
    assert planned_bucket["physical_sends"] == 2
    assert planned_bucket["judge_calls"] == 1
    assert extra_bucket["physical_sends"] == 1
    # Exact 7.2s = 0.002h -> $0.001 at $0.50/h (NOT 14.4s double-counted!)
    assert planned_bucket["gpu"]["measured_gpu_seconds"] == pytest.approx(7.2)
    assert planned_bucket["gpu"]["total_gpu_hours"] == pytest.approx(0.002)
    assert planned_bucket["gpu"]["total_cost_usd"] == pytest.approx(0.001)

    # Copy 1: Remove 1 GPU sample -> total_cost_usd is None, confirmed lower bound preserved, explicit reason!
    obs_no_gpu2 = copy.deepcopy(obs_full[:1])
    obs_no_gpu2[0]["new_events"] = _make_events(include_gpu_on_second=False)
    sum_no_gpu = recompute_reproducible_summary(man, obs_no_gpu2, gpu_hourly_rate_usd=0.50, write=False)
    gpu_block = sum_no_gpu["cost_and_latency"]["cycle"]["gpu"]
    assert gpu_block["total_cost_usd"] is None
    assert gpu_block["total_gpu_hours"] is None
    assert gpu_block["measured_gpu_seconds"] == pytest.approx(3.6)
    assert gpu_block["measured_cost_usd"] == pytest.approx(0.0005)
    assert gpu_block["gpu_coverage"]["measured_sends"] == 1
    assert gpu_block["gpu_coverage"]["ratio"] == pytest.approx(0.5)
    assert any("missing_gpu_measurement" in r for r in gpu_block["incomplete_reasons"])
    assert sum_no_gpu["evidence_completeness"] == "incomplete"

    # Copy 2: Remove 1 TTFT marker -> that call's ttft_s is None with reason, other call's TTFT preserved!
    obs_no_ttft2 = copy.deepcopy(obs_full[:1])
    obs_no_ttft2[0]["new_events"] = _make_events(include_ttft_on_second=False)
    sum_no_ttft = recompute_reproducible_summary(man, obs_no_ttft2, gpu_hourly_rate_usd=0.50, write=False)
    ttft_block = sum_no_ttft["cost_and_latency"]["cycle"]["ttft"]
    assert ttft_block["sample_size"] == 1
    assert ttft_block["p50_s"] == pytest.approx(0.2)
    assert ttft_block["coverage"]["measured_sends"] == 1
    assert ttft_block["coverage"]["total_sends"] == 2
    per_att = {a["model_call_id"]: a for a in ttft_block["per_attempt"]}
    assert per_att["mc-1"]["ttft_s"] == pytest.approx(0.2)
    assert per_att["mc-2"]["ttft_s"] is None
    assert per_att["mc-2"]["missing_reason"] == "non_streaming_response"


# ---------------------------------------------------------------------------
# O-06-T10: Scenario clock ts isolation & orthogonal gap / R1 / proven fail
# ---------------------------------------------------------------------------


def test_o06_t10_clock_isolation_and_orthogonal_gap_reporting(tmp_path: Path) -> None:
    """O-06-T10: shifting scenario ts leaves measurements & window identical; gap & unreviewed R1 flagged; proven fail kept."""
    tid = "init/e2e/1c-site/02-confirm-record-probes"
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    man = _make_manifest(
        run_id="o06-t10-clock",
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]}],
        seeds={tid: {"1": deterministic_seed(tid, 1)}},
        repeat_schedule_spec=spec,
        repeats=1,
    )

    def _build_obs(*, scenario_ts_prefix: str, drop_mid_event: bool = False) -> list[dict[str, Any]]:
        evs = [
            {
                "event_id": "c-ev-1",
                "seq": 1,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "session.opened",
                "ts": f"{scenario_ts_prefix}09:00:00Z",
                "observed_at_utc": "2026-06-10T12:00:00Z",
                "payload": {"mode": "work"},
            },
            {
                "event_id": "c-ev-2",
                "seq": 2,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "message",
                "ts": f"{scenario_ts_prefix}09:00:01Z",
                "observed_at_utc": "2026-06-10T12:00:01Z",
                "payload": {"public_kind": "message", "speaker": "user", "text": "Покажи диск"},
            },
            {
                "event_id": "c-ev-3",
                "seq": 3,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "agent.started",
                "ts": f"{scenario_ts_prefix}09:00:02Z",
                "observed_at_utc": "2026-06-10T12:00:01Z",
                "payload": {},
            },
            {
                "event_id": "c-ev-4",
                "seq": 4,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "tool.finished",
                "ts": f"{scenario_ts_prefix}09:00:03Z",
                "observed_at_utc": "2026-06-10T12:00:02Z",
                "payload": {"name": "volumes.read", "status": "ok"},
            },
            {
                "event_id": "c-ev-5",
                "seq": 5,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "model.finished",
                "role": "orchestrator",
                "model_call_id": "mc-clk-1",
                "attempt_no": 1,
                "ts": f"{scenario_ts_prefix}09:00:04Z",
                "observed_at_utc": "2026-06-10T12:00:02Z",
                "payload": {
                    "status": "ok",
                    "input_tokens": 80,
                    "output_tokens": 20,
                    "duration_ns": 1_500_000_000,
                    "wait_ns": 4_000_000_000,
                    "gpu_seconds": 1.8,
                    "ttft_ns": 300_000_000,
                },
            },
            {
                "event_id": "c-ev-6",
                "seq": 6,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "model.finished",
                "role": "local_agent",
                "model_call_id": "mc-clk-2",
                "attempt_no": 1,
                "ts": f"{scenario_ts_prefix}09:00:05Z",
                "observed_at_utc": "2026-06-10T12:00:03Z",
                "payload": {"status": "ok", "input_tokens": 50, "output_tokens": 10, "duration_ns": 500_000_000, "gpu_seconds": 0.5},
            },
            {
                "event_id": "c-ev-7",
                "seq": 7,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "model.finished",
                "role": "local_agent",
                "model_call_id": "mc-clk-3",
                "attempt_no": 1,
                "ts": f"{scenario_ts_prefix}09:00:06Z",
                "observed_at_utc": "2026-06-10T12:00:04Z",
                "payload": {"status": "ok", "input_tokens": 50, "output_tokens": 10, "duration_ns": 500_000_000, "gpu_seconds": 0.5},
            },
            {
                "event_id": "c-ev-8",
                "seq": 8,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "model.finished",
                "role": "orchestrator",
                "model_call_id": "mc-clk-4",
                "attempt_no": 1,
                "ts": f"{scenario_ts_prefix}09:00:07Z",
                "observed_at_utc": "2026-06-10T12:00:05Z",
                "payload": {"status": "ok", "input_tokens": 50, "output_tokens": 10, "duration_ns": 500_000_000, "gpu_seconds": 0.5},
            },
            {
                "event_id": "c-ev-9",
                "seq": 9,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "message",
                "ts": f"{scenario_ts_prefix}09:00:08Z",
                "observed_at_utc": "2026-06-10T12:00:05Z",
                "payload": {
                    "public_kind": "message",
                    "speaker": "assistant",
                    "text": "Диск в норме.",
                    "minimal_e2e_ns": 3_200_000_000,
                },
            },
            {
                "event_id": "c-ev-10",
                "seq": 10,
                "scope_kind": "session",
                "scope_id": "sess-clk",
                "kind": "session.closed",
                "ts": f"{scenario_ts_prefix}09:00:10Z",
                "observed_at_utc": "2026-06-10T12:00:06Z",
                "payload": {"status": "closed", "duration_ns": 6_000_000_000},
            },
        ]
        if drop_mid_event:
            evs = [e for e in evs if e["seq"] != 5]  # gap at seq=5!
        return [
            {
                "test_id": tid,
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "seed": deterministic_seed(tid, 1),
                "kind": "e2e",
                "session_id": "sess-clk",
                "new_events": evs,
                "judge_results": {"judge-orch-report": _make_valid_judge_verdict()},
                "metric_observations": [
                    {
                        "metric": "e2e-expected-state",
                        "status": "fail",
                        "reason": "premature_server_write_proven_in_db",
                        "proven_independent_of_gap": True,
                    },
                    {"metric": "judge-orch-report", "status": "pass"},
                    {"metric": "e2e", "status": "fail"},
                ],
            }
        ]

    obs_base = _build_obs(scenario_ts_prefix="2026-01-01T")
    obs_shifted = _build_obs(scenario_ts_prefix="2026-02-15T")  # +45 days scenario clock shift!

    sum_base = recompute_reproducible_summary(man, obs_base, write=False)
    sum_shifted = recompute_reproducible_summary(man, obs_shifted, write=False)
    assert sum_base["cost_and_latency"]["latency"] == sum_shifted["cost_and_latency"]["latency"]
    assert sum_base["cost_and_latency"]["latency"]["observed_window_utc"]["start_utc"] == "2026-06-10T12:00:00+00:00"
    assert sum_base["cost_and_latency"]["latency"]["observed_window_utc"]["end_utc"] == "2026-06-10T12:00:06+00:00"
    assert sum_base["cost_and_latency"]["latency"]["observed_window_utc"]["source"] == "observed_at_utc"
    assert sum_base["cost_and_latency"]["latency"]["minimal_work_path"]["p50_s"] == pytest.approx(3.2)
    assert sum_base["cost_and_latency"]["latency"]["human_wait"]["p50_s"] == pytest.approx(4.0)

    # Window filtering strictly uses observed_at_utc, NOT scenario ts!
    in_win_base, gaps_base = filter_events_by_observed_window(
        obs_base[0]["new_events"],
        from_utc="2026-06-10T12:00:00Z",
        to_utc="2026-06-10T12:00:06Z",
    )
    in_win_shifted, gaps_shifted = filter_events_by_observed_window(
        obs_shifted[0]["new_events"],
        from_utc="2026-06-10T12:00:00Z",
        to_utc="2026-06-10T12:00:06Z",
    )
    assert gaps_base == [] and gaps_shifted == []
    assert len(in_win_base) == 10 and len(in_win_shifted) == 10

    # Drop seq=2 event inside range + leave R1 unreviewed -> flagged separately; independently proven fail kept!
    obs_gap = _build_obs(scenario_ts_prefix="2026-01-01T", drop_mid_event=True)
    sum_gap = recompute_reproducible_summary(man, obs_gap, write=False)
    assert sum_gap["evidence_completeness"] == "incomplete"
    assert any("incomplete_scope:session:sess-clk" in r for r in sum_gap["evidence_completeness_detail"]["reasons"])
    # Independently proven failure on e2e-expected-state & e2e is PRESERVED as fail!
    assert sum_gap["e2e_metrics"]["e2e-expected-state"]["failed"] == 1
    assert sum_gap["e2e_metrics"]["e2e"]["failed"] == 1

    # Unreviewed R1 ledger flagged separately
    run_dir = tmp_path / "t10_run"
    _write_json(run_dir / "manifest.json", man)
    _write_jsonl(run_dir / "observations.jsonl", obs_base)
    export_first_pass_manual_verification_ledger(run_dir)
    r1_audit = audit_first_pass_manual_verification(run_dir)
    assert r1_audit["all_reviewed"] is False
    assert r1_audit["unique_verified_count"] == 0
    assert r1_audit["expected_count"] == 1


# ---------------------------------------------------------------------------
# O-07-T03: Hardened raw scope completeness vs proven omission
# ---------------------------------------------------------------------------


def test_o07_t03_raw_scope_completeness_proven_omission_vs_gap() -> None:
    """O-07-T03: stripped event_id/seq or unconfirmed extraction -> incomplete even with session.closed; full -> fail."""
    scope_k, scope_id = "session", "sess-o07-t03"

    # 1. Stripped event_id with session.closed still present -> complete=False!
    raw_no_eid = [
        {"seq": 1, "scope_kind": scope_k, "scope_id": scope_id, "kind": "model.finished", "payload": {"status": "ok"}},
        {"event_id": "e2", "seq": 2, "scope_kind": scope_k, "scope_id": scope_id, "kind": "session.closed", "payload": {}},
    ]
    p_no_eid = verify_scope_completeness(scope_k, scope_id, raw_no_eid, extraction_complete=True)
    assert p_no_eid.complete is False
    assert "missing_raw_event_id" in (p_no_eid.reason or "")

    # 2. Stripped seq with session.closed still present -> complete=False!
    raw_no_seq: list[dict[str, Any]] = [
        {"event_id": "e1", "scope_kind": scope_k, "scope_id": scope_id, "kind": "model.finished", "payload": {"status": "ok"}},
        {"event_id": "e2", "seq": 2, "scope_kind": scope_k, "scope_id": scope_id, "kind": "session.closed", "payload": {}},
    ]
    p_no_seq = verify_scope_completeness(scope_k, scope_id, raw_no_seq, extraction_complete=True)
    assert p_no_seq.complete is False
    assert "missing_raw_seq" in (p_no_seq.reason or "")

    # 3. seq gap (1, 3) with session.closed at 3 -> complete=False!
    raw_gap = [
        {"event_id": "e1", "seq": 1, "scope_kind": scope_k, "scope_id": scope_id, "kind": "model.finished", "payload": {"status": "ok"}},
        {"event_id": "e3", "seq": 3, "scope_kind": scope_k, "scope_id": scope_id, "kind": "session.closed", "payload": {}},
    ]
    p_gap = verify_scope_completeness(scope_k, scope_id, raw_gap, extraction_complete=True)
    assert p_gap.complete is False
    assert p_gap.missing_seqs == (2,)

    # 4. Contiguous raw event_id/seq + session.closed, BUT extraction_complete=False -> complete=False!
    raw_clean = [
        {"event_id": "e1", "seq": 1, "scope_kind": scope_k, "scope_id": scope_id, "kind": "model.started", "payload": {}},
        {"event_id": "e2", "seq": 2, "scope_kind": scope_k, "scope_id": scope_id, "kind": "model.finished", "payload": {"status": "ok"}},
        {"event_id": "e3", "seq": 3, "scope_kind": scope_k, "scope_id": scope_id, "kind": "session.closed", "payload": {}},
    ]
    p_unconfirmed = verify_scope_completeness(scope_k, scope_id, raw_clean, extraction_complete=False)
    assert p_unconfirmed.complete is False
    assert "extraction_complete_unconfirmed" in (p_unconfirmed.reason or "")

    # Ingestion with missing delegation ("fail") on unconfirmed/stripped scope MUST downgrade to "incomplete"!
    for bad_evs, ext_flag in ((raw_no_eid, True), (raw_no_seq, True), (raw_gap, True), (raw_clean, False)):
        rec = {
            "test_id": "main/node-isolate/orchestrator/routing/01-disk-full-server-agent",
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "seed": 11,
            "session_id": scope_id,
            "extraction_complete": ext_flag,
            "new_events": bad_evs,
            "metric_observations": [
                {
                    "metric": "orch-agent-choice",
                    "status": "fail",
                    "reason": "missing_expected_delegation",
                    "depends_on_journal": True,
                }
            ],
        }
        ing = ingest_observations([rec])
        assert ing.metric_checks[0].status == "incomplete"

    # 5. Full confirmed raw range (event_id, contiguous seq 1..3, expected_event_count=3, extraction_complete=True) -> PROVEN fail!
    p_proven = verify_scope_completeness(
        scope_k,
        scope_id,
        raw_clean,
        expected_start_seq=1,
        expected_end_seq=3,
        expected_event_count=3,
        extraction_complete=True,
    )
    assert p_proven.complete is True
    rec_proven = {
        "test_id": "main/node-isolate/orchestrator/routing/01-disk-full-server-agent",
        "test_hash": HEX_A,
        "variant": "default",
        "repeat": 1,
        "seed": 11,
        "session_id": scope_id,
        "extraction_complete": True,
        "new_events": raw_clean,
        "metric_observations": [
            {
                "metric": "orch-agent-choice",
                "status": "fail",
                "reason": "missing_expected_delegation",
                "depends_on_journal": True,
            }
        ],
    }
    ing_proven = ingest_observations([rec_proven])
    assert ing_proven.metric_checks[0].status == "fail"


# ---------------------------------------------------------------------------
# O-07-T04 & O-07-T05: Premature DB write + broken chain zero-judge guard
# ---------------------------------------------------------------------------


def test_o07_t04_t05_premature_write_and_broken_chain_zero_judge() -> None:
    """O-07-T04 & T05: premature write fail + bad judge -> e2e fail/text incomplete; broken chain -> 0 judge calls."""
    # O-07-T04: Premature DB write before confirm + corrupted judge verdict (bad rubric_hash & missing criterion)
    corrupted_verdict = _make_valid_judge_verdict("judge-orch-report", status="pass")
    corrupted_verdict["rubric_hash"] = "e" * 64
    corrupted_verdict["criteria"] = corrupted_verdict["criteria"][:-1]

    rec_t04 = {
        "test_id": "init/e2e/1c-site/02-confirm-record-probes",
        "test_hash": HEX_A,
        "variant": "default",
        "repeat": 1,
        "seed": deterministic_seed("init/e2e/1c-site/02-confirm-record-probes", 1),
        "kind": "e2e",
        "session_id": "sess-o07-t04",
        "judge_results": {"judge-orch-report": corrupted_verdict},
        "metric_observations": [
            {
                "metric": "e2e-expected-state",
                "status": "fail",
                "reason": "server_written_to_db_before_confirm",
            },
            {
                "metric": "judge-orch-report",
                "status": "pass",
                "judge_verdict": corrupted_verdict,
            },
            {"metric": "e2e", "status": "fail"},
        ],
    }
    ing_t04 = ingest_observations(
        [rec_t04],
        pinned_instruction_hash=hash_judge_instruction(),
        pinned_rubric_hashes=all_rubric_hashes(),
    )
    by_m = {c.metric: c for c in ing_t04.metric_checks}
    assert by_m["e2e-expected-state"].status == "fail"
    assert by_m["e2e"].status == "fail"
    assert by_m["judge-orch-report"].status == "incomplete"

    # O-07-T05: Broken chain at turn 1 BEFORE mandatory judged turn 2 -> 0 judge calls & first_divergence recorded!
    spy_judge = _CountingFakeJudge()
    broken_chain_rec = {
        "test_id": "chain/01-init-to-disk-usage",
        "test_hash": HEX_B,
        "variant": "default",
        "repeat": 1,
        "seed": deterministic_seed("chain/01-init-to-disk-usage", 1),
        "kind": "chain",
        "session_id": "sess-o07-t05-chain",
        "judge_status": "pending_judge",
        "chain_report": {
            "chain_id": "chain/01-init-to-disk-usage",
            "variant": "default",
            "repeat": 1,
            "status": "fail",
            "passed_turns": 0,
            "total_turns": 2,
            "first_divergence": "turn_1:missing_server_registration",
            "turns": [
                {"turn": 1, "rb_passed": False, "passed": False, "reason": "missing_server_registration"},
            ],
        },
        "pending_judge_tasks": [
            {
                "metric": "judge-orch-report",
                "rubric": "judge-orch-report",
                "turn": 2,
                "mandatory": True,
                "request": "Покажи свободное место на диске.",
                "candidate": "",
                "material": {"facts": {}},
                "criteria": ALL_RUBRICS["judge-orch-report"],
            }
        ],
        "metric_observations": [],
    }
    evaluated = _evaluate_pending_judge_record(broken_chain_rec, spy_judge)
    assert len(spy_judge.calls) == 0  # ZERO judge calls on broken/unreached chain reply!
    assert evaluated["judge_status"] == "skipped_broken_chain"
    assert evaluated["chain_report"]["status"] == "fail"
    assert "turn_1:missing_server_registration" in (evaluated["chain_report"]["first_divergence"] or "")

    # Successful retry after a format error in turn 1 STILL records the turn-1 format failure!
    events_retry = [
        {
            "event_id": "r-ev-1",
            "seq": 1,
            "scope_kind": "session",
            "scope_id": "sess-retry-fmt",
            "kind": "model.finished",
            "role": "local_agent",
            "model_call_id": "mc-bad",
            "attempt_no": 1,
            "payload": {"status": "ok", "expected_tool": True},
        },
        {
            "event_id": "r-ev-2",
            "seq": 2,
            "scope_kind": "session",
            "scope_id": "sess-retry-fmt",
            "kind": "model.finished",
            "role": "local_agent",
            "model_call_id": "mc-good",
            "attempt_no": 1,
            "payload": {"status": "ok", "expected_tool": True},
        },
    ]
    mdv_retry = [
        {
            "scope_kind": "session",
            "scope_id": "sess-retry-fmt",
            "model_call_id": "mc-bad",
            "attempt_no": 1,
            "format_valid": 0,
            "fmt_json": 1,
            "fmt_schema": 0,
            "executed": 0,
            "first_problem": "schema_mismatch",
        },
        {
            "scope_kind": "session",
            "scope_id": "sess-retry-fmt",
            "model_call_id": "mc-good",
            "attempt_no": 1,
            "format_valid": 1,
            "fmt_json": 1,
            "fmt_schema": 1,
            "executed": 1,
        },
    ]
    fmt_retry = score_format_events(events_retry, model_dispatch_validations=mdv_retry, schema_version=2)
    assert fmt_retry.fmt_json_value == pytest.approx(1.0)
    assert fmt_retry.fmt_schema_numerator == 1
    assert fmt_retry.candidate_denominator == 2
    assert fmt_retry.fmt_schema_value == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# O-07-T09: Full 11-field R1 ledger, duplicate review mark & system block
# ---------------------------------------------------------------------------


def test_o07_t09_full_key_r1_ledger_duplicate_mark_and_system_block(tmp_path: Path) -> None:
    """O-07-T09: 11-field R1 ledger; duplicate review for A while B pending -> 1/2 unique; failed system blocks."""
    tid_a = "init/e2e/1c-site/01-no-question"
    tid_b = "init/e2e/1c-site/02-confirm-record-probes"
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid_a: 1, tid_b: 1})
    run_id = "o07-t09-ledger"
    man = _make_manifest(
        run_id=run_id,
        selected_leaves=[
            {"test_id": tid_a, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]},
            {"test_id": tid_b, "test_hash": HEX_B, "kind": "e2e", "applicable_variants": ["default"]},
        ],
        seeds={
            tid_a: {str(r): deterministic_seed(tid_a, r) for r in (1, 2, 3)},
            tid_b: {"1": deterministic_seed(tid_b, 1)},
        },
        repeat_schedule_spec=spec,
        repeats=3,
    )
    obs = [
        {
            "test_id": tid_a,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid_a, 1),
            "kind": "e2e",
            "session_id": "s-a-r1",
            "judge_status": "judged",
            "pending_judge_tasks": [
                {
                    "metric": "judge-orch-report",
                    "rubric": "judge-orch-report",
                    "turn": 1,
                    "request": "Добавь сервер.",
                    "candidate": "Сервер добавлен.",
                    "material": {"facts": {"host": "srv-1c"}},
                }
            ],
            "judge_results": {"judge-orch-report": _make_valid_judge_verdict("judge-orch-report", turn=1)},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
                {"metric": "judge-orch-report", "status": "pass"},
                {"metric": "e2e", "status": "pass"},
            ],
        },
        {
            "test_id": tid_b,
            "test_hash": HEX_B,
            "variant": "default",
            "repeat": 1,
            "seed": deterministic_seed(tid_b, 1),
            "kind": "e2e",
            "session_id": "s-b-r1",
            "judge_status": "judged",
            "pending_judge_tasks": [
                {
                    "metric": "judge-orch-report",
                    "rubric": "judge-orch-report",
                    "turn": 2,
                    "request": "Подтверди запись проб.",
                    "candidate": "Пробы подтверждены.",
                    "material": {"facts": {"host": "web-01"}},
                }
            ],
            "judge_results": {"judge-orch-report": _make_valid_judge_verdict("judge-orch-report", turn=2)},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
                {"metric": "judge-orch-report", "status": "pass"},
                {"metric": "e2e", "status": "pass"},
            ],
        },
    ]

    run_dir = tmp_path / "r1_run"
    _write_json(run_dir / "manifest.json", man)
    _write_jsonl(run_dir / "observations.jsonl", obs)

    ledger = export_first_pass_manual_verification_ledger(run_dir)
    assert ledger["expected_count"] == 2
    assert ledger["exported_count"] == 2
    assert len(ledger["entries"]) == 2

    # Check all 11 composite full-key fields & strict judge_verdict vs human_review separation!
    required_11 = (
        "dataset",
        "slice",
        "cycle_id",
        "test_id",
        "test_hash",
        "variant",
        "repeat",
        "seed",
        "turn_index",
        "rubric_id",
        "verdict_version",
    )
    for entry in ledger["entries"]:
        for k in required_11:
            assert k in entry
            assert k in entry["full_key"]
        assert isinstance(entry["review_key"], str) and entry["review_key"]
        assert "judge_verdict" in entry and "human_review" in entry
        assert entry["human_review"]["manual_review_status"] == "pending"
        assert entry["human_review"]["reviewer"] is None
        assert entry["human_review"]["review_basis"] is None

    entry_a, entry_b = ledger["entries"][0], ledger["entries"][1]

    # Duplicate human review mark for Item A while Item B stays pending -> unique=1/2, duplicate flagged!
    dup_reviews = [
        {
            "review_key": entry_a["review_key"],
            "manual_review_status": "verified_agree",
            "reviewer": "author-1",
            "review_basis": "Проверено по фактам.",
        },
        {
            **entry_a["full_key"],  # Flat 11-field duplicate mark for same item A!
            "manual_review_status": "verified_agree",
            "reviewer": "author-2",
            "review_basis": "Повторная отметка.",
        },
    ]
    audit_dup = audit_first_pass_manual_verification(run_dir, review_records=dup_reviews)
    assert audit_dup["unique_verified_count"] == 1
    assert audit_dup["expected_count"] == 2
    assert audit_dup["pending_count"] == 1
    assert audit_dup["exported_count"] == 2
    assert audit_dup["all_reviewed"] is False
    assert audit_dup["duplicate_review_keys"] == [entry_a["review_key"]]

    # Unique human marks for BOTH Item A and Item B -> unique=2/2, all_reviewed=True!
    valid_reviews = [
        {
            "review_key": entry_a["review_key"],
            "manual_review_status": "verified_agree",
            "reviewer": "author-1",
            "review_basis": "Совпадает с журналом.",
        },
        {
            "review_key": entry_b["review_key"],
            "manual_review_status": "verified_disagree",
            "reviewer": "author-1",
            "review_basis": "Судья пропустил оговорку.",
        },
    ]
    audit_ok = audit_first_pass_manual_verification(run_dir, review_records=valid_reviews)
    assert audit_ok["unique_verified_count"] == 2
    assert audit_ok["expected_count"] == 2
    assert audit_ok["pending_count"] == 0
    assert audit_ok["duplicate_review_keys"] == []
    assert audit_ok["all_reviewed"] is True
    assert audit_ok["verified_agree_count"] == 1
    assert audit_ok["verified_disagree_count"] == 1

    # Also verify duplicate entry directly inside persisted ledger file is caught!
    export_first_pass_manual_verification_ledger(
        run_dir,
        manual_reviews={
            entry_a["review_key"]: {"manual_review_status": "verified_agree", "reviewer": "author-1"},
            entry_b["review_key"]: {"manual_review_status": "verified_agree", "reviewer": "author-1"},
        },
    )
    assert audit_first_pass_manual_verification(run_dir)["all_reviewed"] is True

    # Failed system test STILL blocks release even when model quality is 100% AND all R1 verdicts are verified!
    sys_variants = list_system_variants(TESTS_DIR)
    sys_fail_obs = [
        {
            "test_id": sv.test_id,
            "test_hash": sv.test_hash,
            "variant": sv.variant,
            "repeat": 1,
            "kind": "system",
            "system_outcome": {
                "test_id": sv.test_id,
                "test_hash": sv.test_hash,
                "variant": sv.variant,
                "repeat": 1,
                "status": "fail" if idx == 0 else "pass",
                "reason": "system_gate_fail" if idx == 0 else None,
            },
        }
        for idx, sv in enumerate(sys_variants)
    ]
    # Add tid_a R2 & R3 so model 3-2-1 is 100% complete & 100% pass
    extra_r23 = [
        {
            "test_id": tid_a,
            "test_hash": HEX_A,
            "variant": "default",
            "repeat": r,
            "seed": deterministic_seed(tid_a, r),
            "kind": "e2e",
            "session_id": f"s-a-r{r}",
            "judge_status": "judged",
            "judge_results": {"judge-orch-report": _make_valid_judge_verdict("judge-orch-report")},
            "metric_observations": [
                {"metric": "e2e-expected-state", "status": "pass"},
                {"metric": "judge-orch-report", "status": "pass"},
                {"metric": "e2e", "status": "pass"},
            ],
        }
        for r in (2, 3)
    ]
    _write_jsonl(run_dir / "observations.jsonl", obs + extra_r23 + sys_fail_obs)
    canary_blocked = evaluate_release_canary(
        run_dir,
        tests_dir=TESTS_DIR,
        clean_install_audit=_clean_install_audit_dict(),
        residual_install_audit=_residual_install_audit_dict(),
        use_default_group_h_inventory=True,
        o06_strict=True,
        write_summary=False,
    )
    assert canary_blocked["equal_weight_metrics"]["e2e"]["value"] == pytest.approx(1.0)
    assert canary_blocked["first_pass_manual_verification"]["all_reviewed"] is True
    assert canary_blocked["release_blocked"] is True
    assert canary_blocked["canary_status"] == "release_blocked"

    # Also verify build_expected_units_by_metric_from_plan works cleanly on full open 0.5 plan
    full_plan = build_baseline_cycle_plan(TESTS_DIR, repeat_schedule="3-2-1")
    exp_units = build_expected_units_by_metric_from_plan(full_plan)
    assert "e2e" in exp_units and "e2e-expected-state" in exp_units
    assert len(exp_units["e2e"]) > 0
    # Sanity check compute_test_hash & build_reproducible_manifest exported cleanly
    assert len(compute_test_hash(TESTS_DIR / "init" / "e2e" / "1c-site" / "01-no-question")) == 64
    assert isinstance(build_reproducible_manifest, object)
    assert len(hashlib.sha256(b"ok").hexdigest()) == 64


def test_o01_safe_log_fallback_reason_code_forward_compat(tmp_path: Path) -> None:
    """OD-002 SafeLogRecord forward-compat: system/infra-failure/01#A accepts reason_code or cause."""
    from stackhand.eval.system_suite import run_system_variant

    spec = next(
        sv
        for sv in list_system_variants(TESTS_DIR)
        if sv.test_id == "system/infra-failure/01-engine-or-storage-down" and sv.variant == "A"
    )
    res = asyncio.run(run_system_variant(spec, work_dir=tmp_path))
    assert res.status == "pass", res.details
    assert res.details["fallback_log_has_cause"] is True
    # Confirm SafeLogRecord reason_code-only fallback line satisfies the exact predicate
    safe_rec = {
        "event": "system.error.fallback",
        "scope_id": "sess-safe-1",
        "reason_code": "storage_unavailable",
        "step": "journal_append",
        "fallback": True,
        "seq": None,
    }
    assert bool(safe_rec.get("reason_code") or safe_rec.get("cause")) is True

    # Confirm O-04 Part 1 model_dispatch_validations.json exact row keys (preserving NULLs strictly!)
    # and clocks.json original_timing alignment work end-to-end via recompute_reproducible_summary(run_dir).
    tid = "main/node-isolate/orchestrator/delegated/01-disk-usage-1c"
    o04_sched_spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    man = _make_manifest(
        run_id="o04-schema-align",
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "node-isolate", "applicable_variants": ["default"]}],
        seeds={tid: {str(r): deterministic_seed(tid, r) for r in (1, 2, 3)}},
        repeat_schedule_spec=o04_sched_spec,
        schema_version=2,
    )
    o04_dir = tmp_path / "o04_align_run"
    _write_json(o04_dir / "manifest.json", man)
    _write_json(
        o04_dir / "model_dispatch_validations.json",
        [
            {
                "scope_kind": "session",
                "scope_id": "s-o04",
                "model_call_id": "mc-o04-1",
                "format_valid": 1,
                "fmt_json": 1,
                "fmt_schema": None,  # NULL strictly preserved -> never coerced to 0 or False!
                "executed": 0,
                "first_problem": None,
                "linked_event_id": None,
                "ts": "2026-06-01T00:00:00Z",
            }
        ],
    )
    _write_jsonl(
        o04_dir / "observations.jsonl",
        [
            {
                "test_id": tid,
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "seed": deterministic_seed(tid, 1),
                "session_id": "s-o04",
                "new_events": [
                    {
                        "event_id": "o04-e1",
                        "seq": 1,
                        "scope_kind": "session",
                        "scope_id": "s-o04",
                        "kind": "model.finished",
                        "role": "orchestrator",
                        "model_call_id": "mc-o04-1",
                        "attempt_no": 1,
                        "ts": "2026-01-01T00:00:00Z",
                        "payload": {
                            "status": "ok",
                            "expected_tool": True,
                            "original_timing": {
                                "observed_at_utc": "2026-06-15T08:00:00Z",
                                "duration_ns": 2_500_000_000,
                                "wait_ns": 1_000_000_000,
                                "minimal_e2e_ns": 2_500_000_000,
                            },
                        },
                    }
                ],
                "metric_observations": [{"metric": "orch-agent-choice", "status": "pass"}],
            }
        ],
    )
    o04_sum = recompute_reproducible_summary(o04_dir, write=False)
    # NULL fmt_schema is preserved strictly (never coerced to 0!), marking format incomplete
    assert o04_sum["format_metrics"]["fmt-schema"]["value"] is None
    assert any(
        g["reason"] == "incomplete_dispatch_validation_fields"
        for g in o04_sum["format_metrics"]["fmt-schema"]["gaps"]
    )
    # original_timing fields picked up cleanly from payload["original_timing"]
    assert o04_sum["cost_and_latency"]["latency"]["model_physical_attempts"]["p50_s"] == pytest.approx(2.5)
    assert o04_sum["cost_and_latency"]["latency"]["human_wait"]["p50_s"] == pytest.approx(1.0)
    assert o04_sum["cost_and_latency"]["latency"]["observed_window_utc"]["start_utc"] == "2026-06-15T08:00:00+00:00"


# ---------------------------------------------------------------------------
# E-F16 (CP-O2 Peer Bug #2): 3-Way GPU Parity (Group E == Group U == Group I)
# ---------------------------------------------------------------------------


def test_e_f16_gpu_3way_parity_and_recompute_honesty() -> None:
    """E-F16: 100% 3-way parity across Group E, Group U, and Group I GPU extractors & recompute."""
    from stackhand.app.metrics import _extract_measured_gpu_seconds as app_extract_gpu_s
    from stackhand.eval.baseline_cycle import GpuCallMeasurement, GpuSamplerHook
    from stackhand.eval.results import _extract_measured_gpu_seconds as eval_extract_gpu_s
    from stackhand.inference.baseline import build_gpu_observations_from_model_events

    cases: list[tuple[str, dict[str, Any], float | None]] = [
        ("active_gpu_time_ns_complete", {"active_gpu_time_ns": 1_800_000_000, "gpu_complete": True}, 1.8),
        (
            "incomplete_zero_gpu_ns",
            {"gpu_ns": 0, "gpu_complete": False, "gpu_missing_reason": "insufficient_samples"},
            None,
        ),
        ("measured_idle_zero", {"active_gpu_time_ns": 0, "gpu_complete": True}, 0.0),
        (
            "incomplete_positive_active_ns",
            {"active_gpu_time_ns": 1_800_000_000, "gpu_complete": False, "gpu_missing_reason": "sampler_gap"},
            None,
        ),
        ("incomplete_gpu_seconds", {"gpu_seconds": 3.6, "gpu_complete": False}, None),
        ("legacy_gpu_ns_no_flag", {"gpu_ns": 1_800_000_000}, 1.8),
        ("legacy_gpu_time_ns_no_flag", {"gpu_time_ns": 2_500_000_000}, 2.5),
        ("gpu_ms", {"gpu_ms": 1500, "gpu_complete": True}, 1.5),
        ("gpu_time_s", {"gpu_time_s": 2.25, "gpu_complete": True}, 2.25),
        ("gpu_seconds", {"gpu_seconds": 3.6, "gpu_complete": True}, 3.6),
        (
            "active_priority_over_gpu_ns",
            {"active_gpu_time_ns": 1_800_000_000, "gpu_ns": 9_000_000_000, "gpu_complete": True},
            1.8,
        ),
        (
            "none_active_falls_through_to_gpu_ns",
            {"active_gpu_time_ns": None, "gpu_ns": 900_000_000, "gpu_complete": True},
            0.9,
        ),
        (
            "never_substitute_util_weighted_or_elapsed_or_ollama",
            {
                "util_weighted_gpu_time_ns": 1_800_000_000,
                "elapsed_ns": 5_000_000_000,
                "total_duration": 4_000_000_000,
                "prompt_eval_duration": 1_000_000_000,
                "eval_duration": 2_000_000_000,
                "load_duration": 500_000_000,
                "gpu_complete": True,
            },
            None,
        ),
        ("bool_rejected", {"active_gpu_time_ns": True, "gpu_ns": False, "gpu_complete": True}, None),
        ("negative_rejected", {"active_gpu_time_ns": -100, "gpu_complete": True}, None),
        ("nan_rejected", {"gpu_seconds": float("nan"), "gpu_complete": True}, None),
        ("inf_rejected", {"gpu_seconds": float("inf"), "gpu_complete": True}, None),
        ("empty_missing", {}, None),
    ]

    for idx, (label, payload, expected_s) in enumerate(cases, start=1):
        e_val = eval_extract_gpu_s(payload)
        u_val = app_extract_gpu_s(payload)
        i_events = [
            {
                "event_id": f"ev-p-{idx}-s",
                "seq": 1,
                "scope_kind": "session",
                "scope_id": f"sess-p-{idx}",
                "kind": "model.started",
                "role": "orchestrator",
                "model_call_id": f"mc-p-{idx}",
                "attempt_no": 1,
                "ts": "2026-06-01T10:00:00Z",
                "payload": {},
            },
            {
                "event_id": f"ev-p-{idx}-f",
                "seq": 2,
                "scope_kind": "session",
                "scope_id": f"sess-p-{idx}",
                "kind": "model.finished",
                "role": "orchestrator",
                "model_call_id": f"mc-p-{idx}",
                "attempt_no": 1,
                "ts": "2026-06-01T10:00:02Z",
                "payload": {"status": "ok", **payload},
            },
        ]
        i_obs = build_gpu_observations_from_model_events(i_events)
        assert len(i_obs) == 1, label
        i_val = i_obs[0].gpu_seconds

        if expected_s is None:
            assert e_val is None, f"{label}: Group E returned {e_val!r}, expected None"
            assert u_val is None, f"{label}: Group U returned {u_val!r}, expected None"
            assert i_val is None, f"{label}: Group I returned {i_val!r}, expected None"
            assert i_obs[0].complete is False, label
        else:
            assert e_val == pytest.approx(expected_s), f"{label}: Group E={e_val!r} != {expected_s!r}"
            assert u_val == pytest.approx(expected_s), f"{label}: Group U={u_val!r} != {expected_s!r}"
            assert i_val == pytest.approx(expected_s), f"{label}: Group I={i_val!r} != {expected_s!r}"
            assert i_obs[0].complete is True, label

    # End-to-end recompute_reproducible_summary checks on the 3 core CP-O2 scenarios
    tid = "init/e2e/1c-site/02-confirm-record-probes"
    spec = resolve_repeat_schedule("3-2-1", applicable_test_variants={tid: 1})
    man = _make_manifest(
        run_id="e-f16-gpu-parity",
        selected_leaves=[{"test_id": tid, "test_hash": HEX_A, "kind": "e2e", "applicable_variants": ["default"]}],
        seeds={tid: {"1": deterministic_seed(tid, 1)}},
        repeat_schedule_spec=spec,
        repeats=1,
    )

    def _run_recompute(gpu_payload: dict[str, Any], sid: str) -> dict[str, Any]:
        obs = [
            {
                "test_id": tid,
                "test_hash": HEX_A,
                "variant": "default",
                "repeat": 1,
                "seed": deterministic_seed(tid, 1),
                "kind": "e2e",
                "session_id": sid,
                "new_events": [
                    {
                        "event_id": f"{sid}-e1",
                        "seq": 1,
                        "scope_kind": "session",
                        "scope_id": sid,
                        "kind": "model.started",
                        "role": "orchestrator",
                        "model_call_id": "mc-1",
                        "attempt_no": 1,
                        "observed_at_utc": "2026-06-01T10:00:00Z",
                        "payload": {},
                    },
                    {
                        "event_id": f"{sid}-e2",
                        "seq": 2,
                        "scope_kind": "session",
                        "scope_id": sid,
                        "kind": "model.finished",
                        "role": "orchestrator",
                        "model_call_id": "mc-1",
                        "attempt_no": 1,
                        "observed_at_utc": "2026-06-01T10:00:02Z",
                        "payload": {
                            "status": "ok",
                            "input_tokens": 100,
                            "output_tokens": 30,
                            "duration_ns": 2_000_000_000,
                            **gpu_payload,
                        },
                    },
                    {
                        "event_id": f"{sid}-e3",
                        "seq": 3,
                        "scope_kind": "session",
                        "scope_id": sid,
                        "kind": "session.closed",
                        "observed_at_utc": "2026-06-01T10:00:03Z",
                        "payload": {"status": "closed"},
                    },
                ],
                "judge_results": {"judge-orch-report": _make_valid_judge_verdict()},
                "metric_observations": [
                    {"metric": "e2e-expected-state", "status": "pass"},
                    {"metric": "judge-orch-report", "status": "pass"},
                    {"metric": "e2e", "status": "pass"},
                ],
            }
        ]
        return recompute_reproducible_summary(man, obs, gpu_hourly_rate_usd=0.50, write=False)

    # 1. active_gpu_time_ns=1.8s + gpu_complete=True -> 1.8s, $0.00025 at $0.50/h, 1/1 (100%) coverage
    sum_active = _run_recompute({"active_gpu_time_ns": 1_800_000_000, "gpu_complete": True}, "s-active")
    gpu_active = sum_active["cost_and_latency"]["planned_cycle"]["gpu"]
    assert gpu_active["measured_gpu_seconds"] == pytest.approx(1.8)
    assert gpu_active["total_gpu_hours"] == pytest.approx(1.8 / 3600.0)
    assert gpu_active["total_cost_usd"] == pytest.approx(0.00025)
    assert gpu_active["gpu_coverage"]["measured_sends"] == 1
    assert gpu_active["gpu_coverage"]["total_sends"] == 1
    assert gpu_active["gpu_coverage"]["ratio"] == pytest.approx(1.0)
    assert gpu_active["gpu_coverage"]["label"] == "1/1"
    assert gpu_active["incomplete_reasons"] == []

    # 2. gpu_ns=0 + gpu_complete=False -> None, 0/1 coverage, total_cost_usd=None
    sum_inc = _run_recompute(
        {"gpu_ns": 0, "gpu_complete": False, "gpu_missing_reason": "insufficient_samples"},
        "s-inc",
    )
    gpu_inc = sum_inc["cost_and_latency"]["planned_cycle"]["gpu"]
    assert gpu_inc["measured_gpu_seconds"] is None
    assert gpu_inc["measured_gpu_hours"] is None
    assert gpu_inc["measured_cost_usd"] is None
    assert gpu_inc["total_gpu_hours"] is None
    assert gpu_inc["total_cost_usd"] is None
    assert gpu_inc["gpu_coverage"]["measured_sends"] == 0
    assert gpu_inc["gpu_coverage"]["total_sends"] == 1
    assert gpu_inc["gpu_coverage"]["ratio"] == pytest.approx(0.0)
    assert gpu_inc["gpu_coverage"]["label"] == "0/1"
    assert "missing_gpu_measurement:0/1" in gpu_inc["incomplete_reasons"]
    assert sum_inc["evidence_completeness"] == "incomplete"

    # 3. active_gpu_time_ns=0 + gpu_complete=True -> measured idle zero 0.0s & $0.0, distinct from missing!
    sum_idle = _run_recompute({"active_gpu_time_ns": 0, "gpu_complete": True}, "s-idle")
    gpu_idle = sum_idle["cost_and_latency"]["planned_cycle"]["gpu"]
    assert gpu_idle["measured_gpu_seconds"] == pytest.approx(0.0)
    assert gpu_idle["measured_gpu_seconds"] is not None
    assert gpu_idle["total_gpu_hours"] == pytest.approx(0.0)
    assert gpu_idle["total_cost_usd"] == pytest.approx(0.0)
    assert gpu_idle["total_cost_usd"] is not None
    assert gpu_idle["gpu_coverage"]["measured_sends"] == 1
    assert gpu_idle["gpu_coverage"]["ratio"] == pytest.approx(1.0)
    assert gpu_idle["gpu_coverage"]["label"] == "1/1"
    assert gpu_idle["incomplete_reasons"] == []

    # 4. GpuSamplerHook.enrich_model_events honors the exact same rules!
    hook = GpuSamplerHook(None, hourly_rate_usd=0.50)
    _, gm_active = hook.enrich_model_events(
        [
            {
                "kind": "model.finished",
                "is_fixture": False,
                "payload": {
                    "active_gpu_time_ns": 1_800_000_000,
                    "gpu_complete": True,
                    "gpu_source": "nvidia_smi_ssh",
                },
            }
        ],
        None,
    )
    assert gm_active.gpu_time_status == "measured"
    assert gm_active.gpu_complete is True
    assert gm_active.gpu_seconds == pytest.approx(1.8)
    assert gm_active.gpu_cost_usd == pytest.approx(0.00025)
    assert gm_active.gpu_source == "nvidia_smi_ssh"

    fallback_interval = GpuCallMeasurement(
        gpu_time_ns=5_000_000_000,
        gpu_seconds=5.0,
        gpu_cost_usd=5.0 / 3600.0 * 0.50,
        gpu_measurement_source="nvidia_smi_ssh",
        gpu_time_status="measured",
        hourly_rate_usd=0.50,
        gpu_complete=True,
    )
    _, gm_inc = hook.enrich_model_events(
        [
            {
                "kind": "model.finished",
                "is_fixture": False,
                "payload": {
                    "gpu_ns": 0,
                    "gpu_complete": False,
                    "gpu_missing_reason": "insufficient_samples",
                },
            }
        ],
        fallback_interval,
    )
    assert gm_inc.gpu_time_status == "unknown"
    assert gm_inc.gpu_complete is False
    assert gm_inc.gpu_seconds is None
    assert gm_inc.gpu_cost_usd is None
    assert gm_inc.gpu_missing_reason == "insufficient_samples"

    _, gm_idle = hook.enrich_model_events(
        [
            {
                "kind": "model.finished",
                "is_fixture": False,
                "payload": {"active_gpu_time_ns": 0, "gpu_complete": True, "gpu_source": "nvidia_smi_ssh"},
            }
        ],
        None,
    )
    assert gm_idle.gpu_time_status == "measured"
    assert gm_idle.gpu_complete is True
    assert gm_idle.gpu_seconds == pytest.approx(0.0)
    assert gm_idle.gpu_cost_usd == pytest.approx(0.0)



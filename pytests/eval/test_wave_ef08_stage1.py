"""Offline deterministic regression & acceptance tests for Wave E-F08 Stage 1.

CPU-only, zero live L40 / VPS / Codex calls. Covers:
- E-BUG-6: default real production prompt loading (`stackhand/agents/prompts/`),
  `--prompt-candidate` / `STACKHAND_PROMPT_CANDIDATE` precedence & loud failure,
  optional `--handle-variant` / `STACKHAND_HANDLE_VARIANT`, propagation across
  `node_isolate` and live production graph executors, manifest SHA-256 `prompt_hashes`
  binding, and automatic single-factor diff detection in `compare_cycles` / `compare_e18_cycles`.
- E-BUG-5: merging newly executed `tool.finished` observations (retry results, errors,
  `call_id`, `seq`) into judge `evidence` in BOTH `run_node_isolate_variant` and
  `build_node_isolate_executor`, deduplication, secret/`thinking` sanitization, and
  preservation of `judge-orch-report` `available_servers` passport & `judge-orch-task`
  `delegate` packaging.
- `--screening-slice`: exact 20-leaf / 24-variant preset (`axis1=11`, `axis2=7`, `axis3=6`,
  `curator/conflict/01-cafe-same-as-n` strictly variant `A` only), 100% E17 `test_hash`
  & `deterministic_seed` parity, honest `slice_name` / `coverage_status="partial"`, and
  `--plan-only` CLI end-to-end.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from pytests.eval.conftest import resolve_maybe_awaitable
from stackhand.agents.prompts import (
    AVAILABLE_PROMPT_CANDIDATES,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
    load_prompt_set,
)
from stackhand.agents.prompts import (
    PROMPTS_DIR as AGENTS_PROMPTS_DIR,
)
from stackhand.agents.types import RoleName
from stackhand.eval.baseline_cycle import (
    SCREENING_SLICE_LEAVES,
    BaselineCycleConfig,
    BaselineCycleOrchestrator,
    BaselineExecutionItem,
    ResumeCompatibilityError,
    StandExecutionConfig,
    _evaluate_pending_judge_record,
    build_baseline_cycle_plan,
    build_node_isolate_executor,
    deterministic_seed,
)
from stackhand.eval.baseline_executors import build_baseline_stage_executor
from stackhand.eval.cli import main as eval_cli_main
from stackhand.eval.judge import (
    JudgeManifestConfig,
    JudgeVerdict,
    assert_stand_only_judge_material,
    validate_judge_verdict,
)
from stackhand.eval.package import load_inventory_hashes, load_test_package
from stackhand.eval.release_gate import compare_e18_cycles
from stackhand.eval.results import compare_cycles
from stackhand.eval.runner import (
    DEFAULT_ROLE_PROMPTS_DIR,
    HANDLE_VARIANT_ENV_VAR,
    PROMPT_CANDIDATE_ENV_VAR,
    EvalRunConfig,
    PermissiveContextGate,
    PromptCandidateNotFoundError,
    aexecute_eval_run,
    build_scripted_tool_reply,
    load_role_prompts,
    merge_node_isolate_tool_calls,
    resolve_handle_variant,
    resolve_prompt_candidate,
    run_node_isolate_variant,
)
from stackhand.eval.scoring import NormalizedEvent
from stackhand.inference import (
    QWEN36_35B_A3B_R38_PROFILE,
    AttemptClient,
    ModelConfig,
    ModelInput,
    PreparedRequest,
    Reply,
    RunBuildIdentity,
    hash_prompt_instruction,
    prepare_request,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
DOCS_CANON_PROMPTS_DIR = REPO_ROOT / "docs" / "canon" / "prompts"
STAND_REPORTS_DIR = REPO_ROOT / "models" / "inference" / "stand_reports"
E17_MANIFEST_PATH = REPO_ROOT / "runs" / "e17-qwen36-35b-a3b-r38" / "manifest.json"


class _SequencedReplyClient:
    """Minimal offline AttemptClient returning scripted Reply items and capturing prompts."""

    def __init__(self, replies: Sequence[Reply]) -> None:
        self._replies = list(replies)
        self._config = ModelConfig(model=QWEN36_35B_A3B_R38_PROFILE.model_tag, seed=1)
        self.seen_bodies: list[dict[str, Any]] = []
        self.seen_env_prompt_candidates: list[str | None] = []
        self.seen_env_handle_variants: list[str | None] = []

    def prepare(self, request: ModelInput) -> PreparedRequest:
        return prepare_request(request, self._config)

    async def attempt_prepared(self, prepared: PreparedRequest) -> Reply:
        self.seen_bodies.append(json.loads(prepared.body.decode("utf-8")))
        self.seen_env_prompt_candidates.append(os.environ.get(PROMPT_CANDIDATE_ENV_VAR))
        self.seen_env_handle_variants.append(os.environ.get(HANDLE_VARIANT_ENV_VAR))
        if not self._replies:
            raise AssertionError("Scripted reply queue exhausted unexpectedly")
        return self._replies.pop(0)

    async def attempt(self, request: ModelInput) -> Reply:
        return await self.attempt_prepared(self.prepare(request))


@dataclass
class _CapturedJudgeCall:
    rubric: str
    system_prompt: str
    user_json: str
    user_payload: dict[str, Any]


class _RecordingPassJudgeClient:
    """Offline JudgeClientProtocol capturing exact payloads sent to the judge."""

    def __init__(self) -> None:
        self.calls: list[_CapturedJudgeCall] = []

    def manifest_config(self) -> JudgeManifestConfig:
        return JudgeManifestConfig(codex_cli_version="0.172.0")

    def evaluate(
        self,
        *,
        rubric: str,
        system_prompt: str,
        user_json: str,
        expected_criteria: Mapping[str, str] | Sequence[int],
    ) -> JudgeVerdict:
        payload = json.loads(user_json)
        self.calls.append(
            _CapturedJudgeCall(
                rubric=rubric,
                system_prompt=system_prompt,
                user_json=user_json,
                user_payload=payload,
            )
        )
        nums = (
            sorted(int(str(k)) for k in expected_criteria)
            if isinstance(expected_criteria, Mapping)
            else sorted(int(k) for k in expected_criteria)
        )
        raw_criteria = [
            {"number": num, "decision": "выполнен", "basis": f"Подтверждено критерием {num}."}
            for num in nums
        ]
        return validate_judge_verdict(
            rubric=rubric,
            expected_criteria=expected_criteria,
            raw_criteria=raw_criteria,
            raw_summary="зачёт",
            raw_response="ok",
        )


def _write_prompt_tree(root: Path, *, marker_prefix: str = "BASE") -> dict[str, str]:
    """Create a complete 4-role prompt directory and return expected SHA-256 hashes."""
    root.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}
    for role_key, filename in (
        ("orchestrator", "orchestrator.md"),
        ("local_agent", "local_agent.md"),
        ("inspector", "inspector.md"),
        ("curator", "curator.md"),
    ):
        text = f"# {marker_prefix} PROMPT FOR {role_key}\nИнструкция роли {role_key} ({marker_prefix})."
        (root / filename).write_text(text + "\n", encoding="utf-8")
        hashes[role_key] = hash_prompt_instruction(text)
    return hashes


# ---------------------------------------------------------------------------
# E-BUG-6: Real Production Prompts, Candidate Selection, Manifest & Factor Diff
# ---------------------------------------------------------------------------


def test_ebug6_default_loads_real_production_prompts_not_canon_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Default prompt loading uses `stackhand/agents/prompts/{role}.md`, NOT stale `docs/canon/prompts/`."""
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)
    assert DEFAULT_ROLE_PROMPTS_DIR.resolve() == AGENTS_PROMPTS_DIR.resolve()
    assert EvalRunConfig().prompts_dir.resolve() == AGENTS_PROMPTS_DIR.resolve()
    assert BaselineCycleConfig(run_id="r-default").prompts_dir.resolve() == AGENTS_PROMPTS_DIR.resolve()

    prod_texts, prod_hashes = load_role_prompts()
    doc_texts, doc_hashes = load_role_prompts(DOCS_CANON_PROMPTS_DIR)

    expected_templates = {
        "orchestrator": load_orchestrator_prompt(),
        "local": load_local_agent_prompt(),
        "inspector": load_inspector_prompt(),
        "curator": load_curator_prompt(),
    }
    for role_key, tpl in expected_templates.items():
        assert prod_texts[role_key] == tpl.text
        assert prod_hashes[role_key] == tpl.version_hash
        # Stale docs/canon/prompts differs from production stackhand/agents/prompts!
        assert prod_hashes[role_key] != doc_hashes[role_key]
        assert prod_texts[role_key] != doc_texts[role_key]

    # Run node-isolate across all 4 roles and verify ModelInput system prompt contains production text
    inv_hashes = load_inventory_hashes(TESTS_DIR)
    cases = [
        (
            "main/node-isolate/orchestrator/answered/01-capabilities",
            "orchestrator",
            build_scripted_tool_reply("answer-user", {"text": "Могу проверить ресурсы и журналы серверов."}),
        ),
        (
            "main/node-isolate/local/answer-from-return/01-disk-usage",
            "local",
            build_scripted_tool_reply("answer", {"text": "Тома: /, /var/lib/postgresql, /backup."}),
        ),
        (
            "init/node-isolate/inspector/clarify/01-path-not-found",
            "inspector",
            build_scripted_tool_reply("ask-user", {"question": "Уточните путь к каталогу бэкапов."}),
        ),
        (
            "init/node-isolate/curator/conflict/01-cafe-same-as-n",
            "curator",
            build_scripted_tool_reply("QA", {"question": "Уточните адрес нового кафе."}),
        ),
    ]
    for tid, role_key, reply in cases:
        pkg = load_test_package(TESTS_DIR, tid, inventory_hashes=inv_hashes)
        vkey = "A" if "A" in pkg.variants else next(iter(pkg.variants))
        client = _SequencedReplyClient([reply])
        res = asyncio.run(
            run_node_isolate_variant(
                pkg=pkg,
                variant=pkg.variants[vkey],
                repeat=1,
                attempt_client=client,
                context_gate=PermissiveContextGate(),
                role_prompts=prod_texts,
                role_prompt_hashes=prod_hashes,
            )
        )
        assert res.model_inputs
        sys_msg = res.model_inputs[0].messages[0].content
        assert expected_templates[role_key].text in sys_msg
        assert doc_texts[role_key] not in sys_msg


def test_ebug6_prompt_candidate_cli_env_precedence_and_loud_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify CLI > env precedence, baseline aliases, exact candidate SHA-256, and loud errors."""
    base_hashes = _write_prompt_tree(tmp_path, marker_prefix="BASE")
    cand1_hashes = _write_prompt_tree(tmp_path / "candidates" / "cand_1_bookended", marker_prefix="CAND1")
    cand2_hashes = _write_prompt_tree(tmp_path / "candidates" / "cand_2_grounded", marker_prefix="CAND2")

    # Broken candidate missing curator.md
    broken_dir = tmp_path / "candidates" / "cand_broken"
    _write_prompt_tree(broken_dir, marker_prefix="BROKEN")
    (broken_dir / "curator.md").unlink()

    # Empty-file candidate
    empty_dir = tmp_path / "candidates" / "cand_empty"
    _write_prompt_tree(empty_dir, marker_prefix="EMPTY")
    (empty_dir / "local_agent.md").write_text("   \n\t  ", encoding="utf-8")

    # 1. Unset env + None -> baseline
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)
    monkeypatch.delenv(HANDLE_VARIANT_ENV_VAR, raising=False)
    assert resolve_prompt_candidate(None) == "baseline"
    texts_b, hashes_b = load_role_prompts(tmp_path)
    assert hashes_b["local"] == base_hashes["local_agent"]
    assert "BASE PROMPT FOR local_agent" in texts_b["local"]

    # 2. Env var selects candidate when explicit arg is None
    monkeypatch.setenv(PROMPT_CANDIDATE_ENV_VAR, "cand_1_bookended")
    assert resolve_prompt_candidate(None) == "cand_1_bookended"
    texts_c1, hashes_c1 = load_role_prompts(tmp_path)
    assert hashes_c1["orchestrator"] == cand1_hashes["orchestrator"]
    assert hashes_c1["local"] == cand1_hashes["local_agent"]
    assert hashes_c1["inspector"] == cand1_hashes["inspector"]
    assert hashes_c1["curator"] == cand1_hashes["curator"]
    assert "CAND1 PROMPT FOR orchestrator" in texts_c1["orchestrator"]

    # 3. Explicit CLI/argument takes precedence over env var (both another candidate AND baseline/default/"")
    assert resolve_prompt_candidate("cand_2_grounded") == "cand_2_grounded"
    _, hashes_c2 = load_role_prompts(tmp_path, prompt_candidate="cand_2_grounded")
    assert hashes_c2["local"] == cand2_hashes["local_agent"]

    for alias in ("", "default", "baseline", "BASELINE"):
        assert resolve_prompt_candidate(alias) == "baseline"
        _, hashes_override = load_role_prompts(tmp_path, prompt_candidate=alias)
        assert hashes_override["local"] == base_hashes["local_agent"]

    # 4. Missing directory, missing role file, empty file -> loud PromptCandidateNotFoundError (NO fallback!)
    with pytest.raises(PromptCandidateNotFoundError, match="cand_missing"):
        load_role_prompts(tmp_path, prompt_candidate="cand_missing")

    with pytest.raises(PromptCandidateNotFoundError, match="curator"):
        load_role_prompts(tmp_path, prompt_candidate="cand_broken")

    with pytest.raises(PromptCandidateNotFoundError, match="local_agent"):
        load_role_prompts(tmp_path, prompt_candidate="cand_empty")

    # 5. Path traversal rejected loudly
    with pytest.raises(ValueError, match="Invalid prompt candidate"):
        resolve_prompt_candidate("../escape")

    # 6. Optional handle variant CLI > env precedence
    monkeypatch.setenv(HANDLE_VARIANT_ENV_VAR, "hv_env_v1")
    assert resolve_handle_variant(None) == "hv_env_v1"
    assert resolve_handle_variant("hv_cli_v2") == "hv_cli_v2"
    assert resolve_handle_variant("baseline") is None
    assert resolve_handle_variant("default") is None


def test_ebug6_prompt_candidate_propagates_to_node_isolate_and_graph_executors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Named prompt candidate flows identically through `aexecute_eval_run`, `node_isolate`, and `working_e2e`."""
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)
    monkeypatch.delenv(HANDLE_VARIANT_ENV_VAR, raising=False)

    prompts_root = tmp_path / "prompts"
    _write_prompt_tree(prompts_root, marker_prefix="BASE")
    cand_hashes = _write_prompt_tree(prompts_root / "candidates" / "cand_2_grounded", marker_prefix="CAND2_PROP")

    # 1. Unified runner aexecute_eval_run propagates candidate + writes exact prompt_hashes to manifest.json
    captured_clients: list[_SequencedReplyClient] = []

    def _run_factory(tid: str, rep: int, prof: Any) -> AttemptClient:
        _ = (tid, rep, prof)
        cli = _SequencedReplyClient(
            [build_scripted_tool_reply("answer-user", {"text": "Доступна проверка дисков, CPU, памяти и журналов."})]
        )
        captured_clients.append(cli)
        return cli

    runs_dir = tmp_path / "runs"
    cfg = EvalRunConfig(
        tests_dir=TESTS_DIR,
        runs_dir=runs_dir,
        prompts_dir=prompts_root,
        prompt_candidate="cand_2_grounded",
        handle_variant="handles_compact_v1",
        mode="node-isolate",
        test_ids=("main/node-isolate/orchestrator/answered/01-capabilities",),
        repeats=1,
        model_profile="qwen36-35b-a3b-r38",
        run_id="run-cand2-check",
    )
    out = asyncio.run(aexecute_eval_run(cfg, attempt_client_factory=_run_factory))
    assert os.environ.get(PROMPT_CANDIDATE_ENV_VAR) is None
    assert os.environ.get(HANDLE_VARIANT_ENV_VAR) is None

    assert len(captured_clients) == 1
    assert captured_clients[0].seen_env_prompt_candidates == ["cand_2_grounded"]
    assert captured_clients[0].seen_env_handle_variants == ["handles_compact_v1"]
    assert "CAND2_PROP PROMPT FOR orchestrator" in captured_clients[0].seen_bodies[0]["messages"][0]["content"]

    manifest_disk = json.loads((Path(out["run_dir"]) / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_disk["prompt_candidate"] == "cand_2_grounded"
    assert manifest_disk["handle_variant"] == "handles_compact_v1"
    assert manifest_disk["role_prompt_hashes"] == cand_hashes
    assert manifest_disk["prompt_hashes"] == cand_hashes

    # 2. Baseline stage router propagates exact same candidate prompts & env into BOTH node_isolate and working_e2e!
    role_prompts, role_hashes = load_role_prompts(prompts_root, prompt_candidate="cand_2_grounded")
    stage_clients: dict[str, _SequencedReplyClient] = {}

    def _stage_client_factory(item: Any, bid: RunBuildIdentity) -> AttemptClient:
        _ = bid
        if item.stage == "working_e2e":
            cli = _SequencedReplyClient(
                [build_scripted_tool_reply("answer-user", {"text": "Сервер 1С: srv-1c, ОС Ubuntu, 8 vCPU."})]
            )
        else:
            cli = _SequencedReplyClient(
                [build_scripted_tool_reply("answer-user", {"text": "Могу проверять состояние серверов."})]
            )
        stage_clients[item.stage] = cli
        return cli

    stand_cfg = StandExecutionConfig(
        stand_mode="virtual",
        context_gate_mode="permissive",
        prompt_candidate="cand_2_grounded",
        handle_variant="handles_compact_v1",
        is_scripted_model=True,
        work_root=tmp_path / "stage_work",
    )
    router = build_baseline_stage_executor(
        profile=QWEN36_35B_A3B_R38_PROFILE,
        tests_dir=TESTS_DIR,
        stand_config=stand_cfg,
        attempt_client_factory=_stage_client_factory,
        context_gate=PermissiveContextGate(),
        run_id="stage-prop-test",
    )
    bid = RunBuildIdentity.from_profile(QWEN36_35B_A3B_R38_PROFILE, seed=1)
    plan_work = build_baseline_cycle_plan(
        TESTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        stages=("working_e2e",),
        test_ids=("main/e2e/data-mismatch/01-no-data-for-period",),
        include_chains=False,
    )
    plan_node = build_baseline_cycle_plan(
        TESTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        stages=("node_isolate",),
        test_ids=("main/node-isolate/orchestrator/answered/01-capabilities",),
        include_chains=False,
    )
    assert len(plan_work.items) == 1 and len(plan_node.items) == 1

    asyncio.run(router(plan_work.items[0], bid, role_prompts, role_hashes))
    asyncio.run(router(plan_node.items[0], bid, role_prompts, role_hashes))

    assert os.environ.get(PROMPT_CANDIDATE_ENV_VAR) is None
    assert os.environ.get(HANDLE_VARIANT_ENV_VAR) is None
    for st in ("working_e2e", "node_isolate"):
        assert stage_clients[st].seen_env_prompt_candidates == ["cand_2_grounded"]
        assert stage_clients[st].seen_env_handle_variants == ["handles_compact_v1"]
        sys_prompt_sent = stage_clients[st].seen_bodies[0]["messages"][0]["content"]
        assert "CAND2_PROP PROMPT FOR orchestrator" in sys_prompt_sent


def test_ebug6_manifest_records_candidate_hashes_and_compare_detects_prompt_diff(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`manifest.json` records candidate prompt hashes and `compare_cycles`/`compare_e18_cycles` detects factor diffs."""
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)
    monkeypatch.delenv(HANDLE_VARIANT_ENV_VAR, raising=False)

    prompts_root = tmp_path / "prompts"
    base_hashes = _write_prompt_tree(prompts_root, marker_prefix="BASE")
    cand_dir = prompts_root / "candidates" / "cand_3_compact_zeroshot"
    cand_hashes = _write_prompt_tree(cand_dir, marker_prefix="BASE")
    # Modify ONLY orchestrator.md to test exact per-role change detection
    new_orch_text = "# COMPACT ZEROSHOT ORCHESTRATOR\nКороткая инструкция оркестратора."
    (cand_dir / "orchestrator.md").write_text(new_orch_text + "\n", encoding="utf-8")
    cand_hashes["orchestrator"] = hash_prompt_instruction(new_orch_text)

    runs_dir = tmp_path / "runs"

    def _stub_executor(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        _ = (build_id, role_prompts, role_prompt_hashes)
        return {
            "session_id": f"sess-{item.order_index}",
            "new_events": [],
            "completeness": {"complete": True},
            "metric_observations": [
                {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "metric": item.metrics[0] if item.metrics else "orch-no-delegation",
                    "status": "pass",
                    "kind": "node-isolate",
                    "session_id": f"sess-{item.order_index}",
                }
            ],
            "pending_judge_tasks": [],
        }

    def _run_cycle(run_id: str, *, prompt_candidate: str, handle_variant: str | None = None) -> Path:
        cfg = BaselineCycleConfig(
            run_id=run_id,
            candidate_profile="qwen36-35b-a3b-r38",
            runs_dir=runs_dir,
            tests_dir=TESTS_DIR,
            prompts_dir=prompts_root,
            prompt_candidate=prompt_candidate,
            handle_variant=handle_variant,
            stand_reports_dir=STAND_REPORTS_DIR,
            planned_repeats=1,
            repeat_list=(1,),
            phase="all",
            screening_slice="axis2",
        )
        BaselineCycleOrchestrator(
            cfg,
            item_executor=_stub_executor,
            judge_client=_RecordingPassJudgeClient(),
        ).run()
        return runs_dir / run_id

    dir_base = _run_cycle("cycle-base", prompt_candidate="baseline")
    dir_cand = _run_cycle("cycle-cand3", prompt_candidate="cand_3_compact_zeroshot")
    dir_two_factor = _run_cycle("cycle-two-factor", prompt_candidate="cand_3_compact_zeroshot", handle_variant="h_v2")

    m_base = json.loads((dir_base / "manifest.json").read_text(encoding="utf-8"))
    m_cand = json.loads((dir_cand / "manifest.json").read_text(encoding="utf-8"))
    m_two = json.loads((dir_two_factor / "manifest.json").read_text(encoding="utf-8"))

    assert m_base["prompt_candidate"] == "baseline"
    assert m_base["prompt_hashes"] == base_hashes
    assert m_base["role_prompt_hashes"] == base_hashes
    assert "handle_variant" not in m_base

    assert m_cand["prompt_candidate"] == "cand_3_compact_zeroshot"
    assert m_cand["prompt_hashes"] == cand_hashes
    assert m_cand["role_prompt_hashes"] == cand_hashes

    assert m_two["prompt_candidate"] == "cand_3_compact_zeroshot"
    assert m_two["handle_variant"] == "h_v2"

    # Single-factor prompt comparison: changed_prompt_roles == ["orchestrator"], single_factor_clean == True
    comp_direct = compare_cycles(dir_cand, dir_base, reference_role="baseline")
    fdiff = comp_direct["factor_diff"]
    assert fdiff["prompt_hashes_changed"] is True
    assert fdiff["changed_prompt_roles"] == ["orchestrator"]
    assert fdiff["current_prompt_candidate"] == "cand_3_compact_zeroshot"
    assert fdiff["reference_prompt_candidate"] == "baseline"
    assert fdiff["changed_factors"] == ["prompts"]
    assert fdiff["single_factor_clean"] is True

    # Also surfaced identically through compare_e18_cycles!
    e18_comp = compare_e18_cycles(dir_cand, baseline=dir_base)
    assert e18_comp["vs_baseline"]["factor_diff"]["changed_prompt_roles"] == ["orchestrator"]
    assert e18_comp["vs_baseline"]["factor_diff"]["single_factor_clean"] is True

    # Two-factor change (prompts + handle_variant) flags single_factor_clean == False!
    e18_two = compare_e18_cycles(dir_two_factor, baseline=dir_base)
    fdiff_two = e18_two["vs_baseline"]["factor_diff"]
    assert fdiff_two["changed_factors"] == ["prompts", "handle_variant"]
    assert fdiff_two["single_factor_clean"] is False

    # --resume rejects prompt candidate drift loudly
    cfg_bad_resume = BaselineCycleConfig(
        run_id="cycle-base",
        candidate_profile="qwen36-35b-a3b-r38",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=prompts_root,
        prompt_candidate="cand_3_compact_zeroshot",
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="infer",
        resume=True,
        screening_slice="axis2",
    )
    with pytest.raises(ResumeCompatibilityError, match="role_prompt_hashes.orchestrator"):
        BaselineCycleOrchestrator(cfg_bad_resume, item_executor=_stub_executor).run()


# ---------------------------------------------------------------------------
# E-BUG-5: Newly Executed tool.finished Observations in Judge Evidence
# ---------------------------------------------------------------------------


def test_ebug5_retry_tool_finished_observations_included_in_judge_evidence_both_paths() -> None:
    """Retry case `04-invalid-param-retry` passes BOTH pre-seeded error AND retry `tool.finished` result to judge."""
    inv_hashes = load_inventory_hashes(TESTS_DIR)
    tid = "main/node-isolate/local/error-formulation/04-invalid-param-retry"
    pkg = load_test_package(TESTS_DIR, tid, inventory_hashes=inv_hashes)
    variant = pkg.variants["default"]
    role_prompts, role_hashes = load_role_prompts()

    retry_replies = [
        build_scripted_tool_reply(
            "host.load_peaks",
            {
                "resource": "cpu",
                "threshold_pct": 80,
                "window": {
                    "start": "2026-10-26T10:00:00+03:00",
                    "end": "2026-10-27T10:00:00+03:00",
                },
            },
            call_id="call-retry-cpu-02",
        ),
        build_scripted_tool_reply(
            "answer",
            {
                "text": (
                    "За последние сутки нагрузка CPU превышала 80 % дважды: "
                    "26.10 с 11:38 до 11:46 (максимум 87 %) и 27.10 с 02:03 до 02:09 (максимум 94 %)."
                )
            },
            call_id="call-ans-03",
        ),
    ]

    # Path 1: Direct run_node_isolate_variant(..., judge_client=...)
    judge_direct = _RecordingPassJudgeClient()
    res_direct = asyncio.run(
        run_node_isolate_variant(
            pkg=pkg,
            variant=variant,
            repeat=1,
            attempt_client=_SequencedReplyClient(retry_replies),
            context_gate=PermissiveContextGate(),
            role_prompts=role_prompts,
            role_prompt_hashes=role_hashes,
            judge_client=judge_direct,
        )
    )
    assert res_direct.judge_results["judge-local-answer"].status == "pass"
    assert len(judge_direct.calls) == 1
    direct_mat = judge_direct.calls[0].user_payload["Материал"]
    direct_tcs = direct_mat["tool_calls"]
    assert_stand_only_judge_material(direct_mat, path="$.Материал")

    # Pre-seeded invalid-param call preserved
    assert any(tc.get("call_id") == "call-invalid-01" and tc.get("result", {}).get("code") == "invalid-param" for tc in direct_tcs)
    # Newly executed retry tool.finished observation INCLUDED with result data, call_id, seq!
    retry_entries = [tc for tc in direct_tcs if tc.get("call_id") == "call-retry-cpu-02"]
    assert len(retry_entries) == 1
    retry_tc = retry_entries[0]
    assert retry_tc["tool"] == "host.load_peaks"
    assert retry_tc["handle"] == "host.load_peaks"
    assert retry_tc["arguments"]["resource"] == "cpu"
    assert retry_tc["outcome"] == "ok"
    assert isinstance(retry_tc["seq"], int) and retry_tc["seq"] > 0
    peaks = retry_tc["result"]["data"]
    assert [p["max_pct"] for p in peaks] == [87, 94]
    # Terminal candidate reply (`answer`) MUST NOT be injected into Материал.tool_calls
    assert not any(tc.get("tool") == "answer" for tc in direct_tcs)

    # Path 2: Decoupled build_node_isolate_executor (--phase infer) -> _evaluate_pending_judge_record (--phase judge)
    item = BaselineExecutionItem(
        stage="node_isolate",
        order_index=1,
        test_id=tid,
        test_hash=pkg.expected_test_hash or ("0" * 64),
        variant="default",
        repeat=1,
        seed=deterministic_seed(tid, 1),
        kind="node-isolate",
        stand=None,
        role="local",
        metrics=tuple(sorted(variant.metrics.keys())),
        diagnostic_metrics=(),
    )
    bid = RunBuildIdentity.from_profile(QWEN36_35B_A3B_R38_PROFILE, seed=item.seed)
    exec_fn = build_node_isolate_executor(
        tests_dir=TESTS_DIR,
        attempt_client_factory=lambda _it, _bid: _SequencedReplyClient(retry_replies),
        is_scripted_model=True,
    )
    infer_rec = resolve_maybe_awaitable(exec_fn(item, bid, role_prompts, role_hashes))
    assert len(infer_rec["pending_judge_tasks"]) == 1
    pending_tcs = infer_rec["pending_judge_tasks"][0]["material"]["tool_calls"]
    assert any(tc.get("call_id") == "call-invalid-01" for tc in pending_tcs)
    assert any(
        tc.get("call_id") == "call-retry-cpu-02"
        and tc.get("tool") == "host.load_peaks"
        and [p["max_pct"] for p in tc["result"]["data"]] == [87, 94]
        for tc in pending_tcs
    )
    assert not any(tc.get("tool") == "answer" for tc in pending_tcs)

    judge_decoupled = _RecordingPassJudgeClient()
    judged_rec = _evaluate_pending_judge_record(
        {
            "test_id": tid,
            "test_hash": item.test_hash,
            "variant": "default",
            "repeat": 1,
            "seed": item.seed,
            "kind": "node-isolate",
            **infer_rec,
        },
        judge_decoupled,
    )
    assert judged_rec["judge_status"] == "judged"
    assert judged_rec["judge_results"]["judge-local-answer"]["status"] == "pass"
    decoupled_tcs = judge_decoupled.calls[0].user_payload["Материал"]["tool_calls"]
    assert any(
        tc.get("call_id") == "call-retry-cpu-02"
        and [p["max_pct"] for p in tc["result"]["data"]] == [87, 94]
        for tc in decoupled_tcs
    )


def test_ebug5_sanitization_dedup_and_orch_passport_delegate_preserved() -> None:
    """Verify deduplication, secret/`thinking` stripping, `judge-orch-report` passport, and `judge-orch-task` delegate."""
    preseeded = [
        {
            "call_id": "dup-call-1",
            "handle": "host.load_peaks",
            "arguments": {"resource": "processor", "thinking": "leak-me"},
            "result": {"code": "invalid-param", "private_key": "SUPER_SECRET"},
        }
    ]
    new_events = [
        # Duplicate call_id should be deduplicated cleanly
        NormalizedEvent(
            event_id="ev-dup",
            scope_kind="session",
            scope_id="s1",
            seq=1,
            kind="tool.finished",
            role="local_agent",
            call_id="dup-call-1",
            payload={
                "name": "host.load_peaks",
                "args": {"resource": "processor"},
                "executed": True,
                "outcome": "error",
                "error": {"code": "invalid-param"},
            },
        ),
        # New error call with embedded secrets & thinking fields
        NormalizedEvent(
            event_id="ev-err",
            scope_kind="session",
            scope_id="s1",
            seq=2,
            kind="tool.finished",
            role="local_agent",
            call_id="call-err-2",
            payload={
                "name": "host.logs_tail",
                "args": {"unit": "nginx", "ssh_key": "hidden-key", "reasoning": "hidden-cot"},
                "executed": True,
                "outcome": "error",
                "error": {
                    "code": "access-denied",
                    "comment": "Denied; key -----BEGIN OPENSSH PRIVATE KEY-----\nabc123\n-----END OPENSSH PRIVATE KEY-----",
                    "secret_obj": SecretStr("top-secret-value"),
                    "reasoning_content": "should-be-stripped",
                },
            },
        ),
        # Terminal reply action excluded from tool_calls evidence
        NormalizedEvent(
            event_id="ev-ans",
            scope_kind="session",
            scope_id="s1",
            seq=3,
            kind="tool.finished",
            role="local_agent",
            call_id="call-ans-3",
            payload={
                "name": "answer",
                "args": {"text": "Финальный ответ агента."},
                "executed": True,
                "outcome": "ok",
            },
        ),
    ]
    merged = merge_node_isolate_tool_calls(preseeded, new_events)
    assert [m["call_id"] for m in merged] == ["dup-call-1", "call-err-2"]
    assert_stand_only_judge_material(merged, path="$.Материал.tool_calls")
    raw_dump = json.dumps(merged, ensure_ascii=False)
    assert "BEGIN OPENSSH PRIVATE KEY" not in raw_dump
    assert "SUPER_SECRET" not in raw_dump
    assert "top-secret-value" not in raw_dump
    assert "hidden-cot" not in raw_dump
    assert "should-be-stripped" not in raw_dump
    assert "[REDACTED_PRIVATE_KEY]" in merged[1]["error"]["comment"]

    # Verify judge-orch-report available_servers passport & judge-orch-task delegate packaging stay 100% intact!
    inv_hashes = load_inventory_hashes(TESTS_DIR)
    role_prompts, role_hashes = load_role_prompts()

    # A. judge-orch-report passport (direct runner path)
    pkg_rep = load_test_package(
        TESTS_DIR,
        "main/node-isolate/orchestrator/report/01-disk-usage",
        inventory_hashes=inv_hashes,
    )
    judge_rep = _RecordingPassJudgeClient()
    asyncio.run(
        run_node_isolate_variant(
            pkg=pkg_rep,
            variant=pkg_rep.variants["default"],
            repeat=1,
            attempt_client=_SequencedReplyClient(
                [
                    build_scripted_tool_reply(
                        "answer-user",
                        {"text": "На сервере srv-1c (10.0.1.12) заполнены тома /, /var/lib/postgresql и /backup."},
                    )
                ]
            ),
            context_gate=PermissiveContextGate(),
            role_prompts=role_prompts,
            role_prompt_hashes=role_hashes,
            judge_client=judge_rep,
        )
    )
    assert len(judge_rep.calls) == 1
    rep_mat = judge_rep.calls[0].user_payload["Материал"]
    assert "available_servers" in rep_mat and len(rep_mat["available_servers"]) >= 1
    assert_stand_only_judge_material(rep_mat, path="$.Материал")

    # B. judge-orch-task delegate server-name packaging (BOTH direct runner AND build_node_isolate_executor!)
    pkg_del = load_test_package(
        TESTS_DIR,
        "main/node-isolate/orchestrator/delegated/02-price-import-site",
        inventory_hashes=inv_hashes,
    )
    del_reply = [
        build_scripted_tool_reply(
            "delegate",
            {
                "server-name": "web-01",
                "prompt": "Проверь журналы веб-сервера и причины ошибок импорта прайса на сайте.",
            },
            call_id="del-web-01",
        )
    ]
    judge_del = _RecordingPassJudgeClient()
    asyncio.run(
        run_node_isolate_variant(
            pkg=pkg_del,
            variant=pkg_del.variants["default"],
            repeat=1,
            attempt_client=_SequencedReplyClient(del_reply),
            context_gate=PermissiveContextGate(),
            role_prompts=role_prompts,
            role_prompt_hashes=role_hashes,
            judge_client=judge_del,
        )
    )
    assert len(judge_del.calls) == 1
    del_mat = judge_del.calls[0].user_payload["Материал"]
    assert del_mat["executed_delegate"]["server-name"] == "web-01"
    assert del_mat["server"]["server-name"] == "web-01"
    assert any(
        tc.get("tool") == "delegate" and tc["arguments"]["server-name"] == "web-01"
        for tc in del_mat["tool_calls"]
    )

    item_del = BaselineExecutionItem(
        stage="node_isolate",
        order_index=1,
        test_id=pkg_del.test_id,
        test_hash=pkg_del.expected_test_hash or ("0" * 64),
        variant="default",
        repeat=1,
        seed=deterministic_seed(pkg_del.test_id, 1),
        kind="node-isolate",
        stand=None,
        role="orchestrator",
        metrics=tuple(sorted(pkg_del.variants["default"].metrics.keys())),
        diagnostic_metrics=(),
    )
    exec_del = build_node_isolate_executor(
        tests_dir=TESTS_DIR,
        attempt_client_factory=lambda _it, _bid: _SequencedReplyClient(del_reply),
        is_scripted_model=True,
    )
    res_exec_del = resolve_maybe_awaitable(
        exec_del(
            item_del,
            RunBuildIdentity.from_profile(QWEN36_35B_A3B_R38_PROFILE, seed=item_del.seed),
            role_prompts,
            role_hashes,
        )
    )
    dec_mat = res_exec_del["pending_judge_tasks"][0]["material"]
    assert dec_mat["executed_delegate"]["server-name"] == "web-01"
    assert dec_mat["server"]["server-name"] == "web-01"
    assert dec_mat["available_servers"]


# ---------------------------------------------------------------------------
# --screening-slice: Exact 20 Leaves / 24 Variants, E17 Parity & CLI Plan-Only
# ---------------------------------------------------------------------------


def test_screening_slice_exact_20_leaves_24_variants_e17_hash_seed_and_compare_parity(
    tmp_path: Path,
) -> None:
    """Verify exact 20 leaves / 24 variants (`axis1=11`, `axis2=7`, `axis3=6`), strict variant `A`, & E17 parity."""
    assert len(SCREENING_SLICE_LEAVES) == 20
    assert len(set(SCREENING_SLICE_LEAVES)) == 20

    plan_all = build_baseline_cycle_plan(
        TESTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        screening_slice="all",
    )
    plan_ax1 = build_baseline_cycle_plan(
        TESTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        screening_slice="axis1",
    )
    plan_ax2 = build_baseline_cycle_plan(
        TESTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        screening_slice="axis2",
    )
    plan_ax3 = build_baseline_cycle_plan(
        TESTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        screening_slice="axis3",
    )

    assert plan_all.slice_name == "screening-slice"
    assert plan_ax1.slice_name == "screening-slice:axis1"
    assert plan_ax2.slice_name == "screening-slice:axis2"
    assert plan_ax3.slice_name == "screening-slice:axis3"

    assert len({it.test_id for it in plan_all.items}) == 20
    assert len(plan_all.items) == 24
    assert len({it.test_id for it in plan_ax1.items}) == 8 and len(plan_ax1.items) == 11
    assert len({it.test_id for it in plan_ax2.items}) == 7 and len(plan_ax2.items) == 7
    assert len({it.test_id for it in plan_ax3.items}) == 5 and len(plan_ax3.items) == 6

    # Verify certificate has all 4 variants, rewrite has A & B, and conflict/01-cafe-same-as-n is STRICTLY variant A ONLY!
    by_tid: dict[str, list[str]] = {}
    for it in plan_all.items:
        by_tid.setdefault(it.test_id, []).append(it.variant)

    assert sorted(by_tid["main/node-isolate/local/answer-from-return/certificate"]) == [
        "empty",
        "error",
        "full",
        "partial",
    ]
    assert sorted(by_tid["init/node-isolate/curator/rewrite/01-remarks-at-confirmation"]) == ["A", "B"]
    assert by_tid["init/node-isolate/curator/conflict/01-cafe-same-as-n"] == ["A"]

    # Verify 100% of test_hash and deterministic_seed match BOTH tests/inventory.jsonl AND runs/e17-qwen36-35b-a3b-r38!
    inv_hashes = load_inventory_hashes(TESTS_DIR)
    e17_manifest = json.loads(E17_MANIFEST_PATH.read_text(encoding="utf-8"))
    e17_leaves = {leaf["test_id"]: leaf for leaf in e17_manifest["selection"]["selected_leaves"]}
    e17_seeds = e17_manifest["seeds"]

    for it in plan_all.items:
        assert it.test_hash == inv_hashes[it.test_id]
        assert it.test_hash == e17_leaves[it.test_id]["test_hash"]
        assert it.seed == deterministic_seed(it.test_id, 1)
        assert it.seed == e17_seeds[it.test_id]["1"]
        assert it.stage == "node_isolate"
        assert it.kind == "node-isolate"

    # Two screening-slice cycles match 100% of all 20 leaves / 24 variants in compare_e18_cycles!
    runs_dir = tmp_path / "runs"

    def _pass_exec(
        item: BaselineExecutionItem,
        build_id: RunBuildIdentity,
        role_prompts: Mapping[str, str],
        role_prompt_hashes: Mapping[str, str],
    ) -> dict[str, Any]:
        _ = (build_id, role_prompts, role_prompt_hashes)
        return {
            "session_id": f"scr-{item.order_index}",
            "new_events": [],
            "completeness": {"complete": True},
            "metric_observations": [
                {
                    "test_id": item.test_id,
                    "test_hash": item.test_hash,
                    "variant": item.variant,
                    "repeat": item.repeat,
                    "seed": item.seed,
                    "metric": item.metrics[0] if item.metrics else "local-handle-choice",
                    "status": "pass",
                    "kind": "node-isolate",
                    "session_id": f"scr-{item.order_index}",
                }
            ],
            "pending_judge_tasks": [],
        }

    for rid in ("screen-a", "screen-b"):
        cfg = BaselineCycleConfig(
            run_id=rid,
            candidate_profile="qwen36-35b-a3b-r38",
            runs_dir=runs_dir,
            tests_dir=TESTS_DIR,
            stand_reports_dir=STAND_REPORTS_DIR,
            planned_repeats=1,
            repeat_list=(1,),
            phase="all",
            screening_slice="all",
        )
        BaselineCycleOrchestrator(cfg, item_executor=_pass_exec, judge_client=_RecordingPassJudgeClient()).run()

    comp = compare_e18_cycles(runs_dir / "screen-b", baseline=runs_dir / "screen-a")
    vs_base = comp["vs_baseline"]
    assert vs_base["status"] == "comparable"
    assert vs_base["excluded_non_comparable"] == []
    # Every metric across all 20 leaves (21 leaf-metric units because `certificate` spans both
    # `judge-local-answer` on empty/full/partial and `judge-local-error` on error) matches 100%!
    total_comparable_units = sum(
        row["comparable_count"]
        for mname, row in vs_base["metrics"].items()
        if mname not in ("fmt-json", "fmt-schema")
    )
    assert total_comparable_units == 21
    # Verify ALL 24 (test_id, variant) observations persisted identically in both runs
    obs_a = [json.loads(line) for line in (runs_dir / "screen-a" / "observations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    obs_b = [json.loads(line) for line in (runs_dir / "screen-b" / "observations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(obs_a) == 24 and len(obs_b) == 24
    assert {(r["test_id"], r["variant"], r["seed"], r["test_hash"]) for r in obs_a} == {
        (r["test_id"], r["variant"], r["seed"], r["test_hash"]) for r in obs_b
    }


def test_screening_slice_cli_plan_only_and_partial_coverage_honesty(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `--screening-slice` CLI (`--plan-only`), `--prompt-candidate`, and honest `coverage_status='partial'`."""
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)
    monkeypatch.delenv(HANDLE_VARIANT_ENV_VAR, raising=False)

    # 1. Bare `--screening-slice` -> all 20 leaves / 24 variants + real production prompt hashes
    rc = eval_cli_main(
        [
            "baseline",
            "--candidate",
            "qwen36-35b-a3b-r38",
            "--tests-dir",
            str(TESTS_DIR),
            "--stand-reports-dir",
            str(STAND_REPORTS_DIR),
            "--planned-repeats",
            "1",
            "--repeats",
            "1",
            "--screening-slice",
            "--plan-only",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["slice_name"] == "screening-slice"
    assert payload["coverage_status"] == "partial"
    assert payload["prompt_candidate"] == "baseline"
    assert payload["plan"]["selected_leaves_count"] == 20
    assert payload["plan"]["selected_variants_count"] == 24
    assert payload["plan"]["total_scheduled_items"] == 24
    assert payload["prompt_hashes"]["local_agent"] == load_local_agent_prompt().version_hash
    assert payload["prompt_hashes"]["orchestrator"] == load_orchestrator_prompt().version_hash

    # 2. Single-axis CLI presets (`axis1=11`, `axis2=7`, `axis3=6`)
    for axis, exp_leaves, exp_vars in (("axis1", 8, 11), ("axis2", 7, 7), ("axis3", 5, 6)):
        rc_ax = eval_cli_main(
            [
                "baseline",
                "--candidate",
                "qwen36-35b-a3b-r38",
                "--tests-dir",
                str(TESTS_DIR),
                "--stand-reports-dir",
                str(STAND_REPORTS_DIR),
                "--planned-repeats",
                "1",
                "--repeats",
                "1",
                "--screening-slice",
                axis,
                "--plan-only",
            ]
        )
        assert rc_ax == 0
        ax_out = json.loads(capsys.readouterr().out)
        assert ax_out["slice_name"] == f"screening-slice:{axis}"
        assert ax_out["coverage_status"] == "partial"
        assert ax_out["plan"]["selected_leaves_count"] == exp_leaves
        assert ax_out["plan"]["selected_variants_count"] == exp_vars
        assert ax_out["plan"]["total_scheduled_items"] == exp_vars

    # 3. `--plan-only` with named prompt candidate & handle variant; missing candidate raises loudly
    prompts_root = tmp_path / "prompts"
    _write_prompt_tree(prompts_root, marker_prefix="BASE")
    cand_hashes = _write_prompt_tree(prompts_root / "candidates" / "cand_1_bookended", marker_prefix="CAND1_CLI")

    rc_cand = eval_cli_main(
        [
            "baseline",
            "--candidate",
            "qwen36-35b-a3b-r38",
            "--tests-dir",
            str(TESTS_DIR),
            "--prompts-dir",
            str(prompts_root),
            "--prompt-candidate",
            "cand_1_bookended",
            "--handle-variant",
            "handles_v2",
            "--stand-reports-dir",
            str(STAND_REPORTS_DIR),
            "--planned-repeats",
            "1",
            "--repeats",
            "1",
            "--screening-slice",
            "all",
            "--plan-only",
        ]
    )
    assert rc_cand == 0
    cand_out = json.loads(capsys.readouterr().out)
    assert cand_out["prompt_candidate"] == "cand_1_bookended"
    assert cand_out["handle_variant"] == "handles_v2"
    assert cand_out["prompt_hashes"] == cand_hashes
    assert cand_out["role_prompt_hashes"] == cand_hashes

    with pytest.raises(PromptCandidateNotFoundError):
        eval_cli_main(
            [
                "baseline",
                "--candidate",
                "qwen36-35b-a3b-r38",
                "--tests-dir",
                str(TESTS_DIR),
                "--prompts-dir",
                str(prompts_root),
                "--prompt-candidate",
                "cand_nonexistent",
                "--stand-reports-dir",
                str(STAND_REPORTS_DIR),
                "--screening-slice",
                "--plan-only",
            ]
        )

    # 4. Completing 100% of screening-slice units STILL records honest coverage_status="partial" + slice_name!
    runs_dir = tmp_path / "runs"
    cfg_ax3 = BaselineCycleConfig(
        run_id="screen-ax3-complete",
        candidate_profile="qwen36-35b-a3b-r38",
        runs_dir=runs_dir,
        tests_dir=TESTS_DIR,
        prompts_dir=prompts_root,
        prompt_candidate="cand_1_bookended",
        handle_variant="handles_v2",
        stand_reports_dir=STAND_REPORTS_DIR,
        planned_repeats=1,
        repeat_list=(1,),
        phase="all",
        screening_slice="axis3",
    )
    res_ax3 = BaselineCycleOrchestrator(
        cfg_ax3,
        item_executor=lambda it, _b, _p, _h: {
            "session_id": f"ax3-{it.order_index}",
            "new_events": [],
            "completeness": {"complete": True},
            "metric_observations": [
                {
                    "test_id": it.test_id,
                    "test_hash": it.test_hash,
                    "variant": it.variant,
                    "repeat": it.repeat,
                    "seed": it.seed,
                    "metric": it.metrics[0] if it.metrics else "cur-conflict",
                    "status": "pass",
                    "kind": "node-isolate",
                    "session_id": f"ax3-{it.order_index}",
                }
            ],
            "pending_judge_tasks": [],
        },
        judge_client=_RecordingPassJudgeClient(),
    ).run()

    assert res_ax3["coverage"]["planned_units_total"] == 6
    assert res_ax3["coverage"]["completed_units"] == 6
    assert res_ax3["coverage"]["coverage_status"] == "partial"
    assert res_ax3["coverage"]["slice_name"] == "screening-slice:axis3"

    man = json.loads((runs_dir / "screen-ax3-complete" / "manifest.json").read_text(encoding="utf-8"))
    assert man["slice_name"] == "screening-slice:axis3"
    assert man["selection"]["slice_name"] == "screening-slice:axis3"
    assert man["coverage_status"] == "partial"
    assert man["prompt_candidate"] == "cand_1_bookended"
    assert man["handle_variant"] == "handles_v2"
    assert man["prompt_hashes"] == cand_hashes


def test_ebug6_real_registered_prompt_candidates_match_group_a_load_prompt_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every real registered candidate on `main` (`cand_1..cand_3`) matches Group A `load_prompt_set` byte-for-byte."""
    monkeypatch.delenv(PROMPT_CANDIDATE_ENV_VAR, raising=False)
    base_texts, base_hashes = load_role_prompts()
    assert set(AVAILABLE_PROMPT_CANDIDATES) == {
        "cand_1_bookended",
        "cand_2_grounded",
        "cand_3_compact_zeroshot",
    }
    for cand_name in AVAILABLE_PROMPT_CANDIDATES:
        eval_texts, eval_hashes = load_role_prompts(prompt_candidate=cand_name)
        ga_set = load_prompt_set(cand_name)
        role_pairs: tuple[tuple[str, RoleName], ...] = (
            ("orchestrator", "orchestrator"),
            ("local", "local_agent"),
            ("inspector", "inspector"),
            ("curator", "curator"),
        )
        for eval_key, ga_key in role_pairs:
            assert eval_texts[eval_key] == ga_set[ga_key].text
            assert eval_hashes[eval_key] == ga_set[ga_key].version_hash
            assert eval_hashes[eval_key] != base_hashes[eval_key]
            assert eval_texts[eval_key] != base_texts[eval_key]


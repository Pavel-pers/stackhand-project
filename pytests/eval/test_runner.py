"""Offline unit & acceptance tests for E05 unified runner, production node-isolate, I06 queue & scripted user (F03-T01..T04, Inv 5)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from stackhand.agents import (
    OrchestratorQuotas,
    WorkGraphState,
    project_orchestrator_servers,
)
from stackhand.eval.cli import main as cli_main
from stackhand.eval.judge import JUDGE_MODEL, JUDGE_PROVIDER, JUDGE_REASONING_EFFORT, FakeJudgeClient
from stackhand.eval.package import load_inventory_hashes, load_test_package
from stackhand.eval.runner import (
    EvalRunConfig,
    LiveSessionSnapshot,
    PermissiveContextGate,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedUserDriver,
    build_scripted_tool_reply,
    check_eval_variant_ready,
    compute_seed,
    execute_eval_run,
    load_role_prompts,
    recompute_run_summary,
    run_node_isolate_variant,
    run_system_i06_scenario,
    select_eval_targets,
)
from stackhand.inference import (
    AttemptOutcome,
    ModelConfig,
    ModelInput,
    PreparedRequest,
    SessionCallBudget,
    make_scripted_failure,
    prepare_request,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TESTS_DIR = REPO_ROOT / "tests"
PROMPTS_DIR = REPO_ROOT / "docs" / "canon" / "prompts"


class _CandidateStubClient:
    """Offline non-scripted AttemptClient double modeling a real candidate Ollama model (`is_fixture=False`)."""

    def __init__(self, outcomes: Sequence[AttemptOutcome]) -> None:
        self._outcomes = list(outcomes)
        self._config = ModelConfig(model="stackhand-qwen38-27b:q8", seed=1)

    def prepare(self, request: ModelInput) -> PreparedRequest:
        return prepare_request(request, self._config)

    async def attempt_prepared(self, prepared: PreparedRequest) -> AttemptOutcome:
        return self._outcomes.pop(0)

    async def attempt(self, request: ModelInput) -> AttemptOutcome:
        return await self.attempt_prepared(self.prepare(request))


def test_f03_t01_unified_selection_and_cli_config(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """F03-T01: Uncoded ID, multi-code dedup, code without e2e (0 spurious e2e), SYS->system, chain order & CLI flags."""
    # 1. Explicit uncoded test_id (codes: [])
    uncoded_id = "main/node-isolate/local/answer-from-return/07-raw-path-size"
    plan_uncoded = select_eval_targets(
        EvalRunConfig(tests_dir=TESTS_DIR, mode="all", portion="all", test_ids=(uncoded_id,))
    )
    assert [t.test_id for t in plan_uncoded.targets] == [uncoded_id]
    assert plan_uncoded.targets[0].codes == ()
    assert plan_uncoded.targets[0].hash_verified is True

    # 2. Multi-code leaf (init/node-isolate/curator/summary/01-srv-1c-from-artifact has [IN-2a, X-FIELDS])
    #    Selecting BOTH codes executes that leaf ONCE per repeat!
    plan_multi = select_eval_targets(
        EvalRunConfig(tests_dir=TESTS_DIR, mode="all", portion="all", codes=("IN-2a", "X-FIELDS"))
    )
    ids_multi = [t.test_id for t in plan_multi.targets]
    assert len(ids_multi) == len(set(ids_multi))  # strict deduplication
    curator_target = next(
        t for t in plan_multi.targets if t.test_id == "init/node-isolate/curator/summary/01-srv-1c-from-artifact"
    )
    assert set(curator_target.matched_codes) == {"IN-2a", "X-FIELDS"}
    assert curator_target.step == 2

    # 3. Code with ONLY node-isolate leaves adds ZERO spurious e2e leaves
    plan_node_only = select_eval_targets(
        EvalRunConfig(tests_dir=TESTS_DIR, mode="all", portion="all", codes=("X-FIELDS",))
    )
    assert plan_node_only.targets
    assert all(t.kind == "node-isolate" for t in plan_node_only.targets)
    assert not any(t.kind == "e2e" for t in plan_node_only.targets)

    # 4. SYS selects system leaves
    plan_sys = select_eval_targets(
        EvalRunConfig(tests_dir=TESTS_DIR, mode="all", portion="all", codes=("SYS",))
    )
    assert plan_sys.targets
    assert all(t.kind == "system" for t in plan_sys.targets)

    # 5. Chain order comes from fixtures/chain.json
    plan_chain = select_eval_targets(
        EvalRunConfig(tests_dir=TESTS_DIR, mode="chain", portion="all", test_ids=("chain/05", "chain/07"))
    )
    by_id = {t.test_id: t for t in plan_chain.targets}
    assert [turn.test_id for turn in by_id["chain/05"].resolved_chains["default"].turns] == [
        "chain/turns/05/01-cpu-day-1c",
        "chain/turns/05/02-cpu-week-web",
    ]
    assert [turn.test_id for turn in by_id["chain/07"].resolved_chains["default"].turns] == [
        "chain/turns/07/01-acc-card-1-remark-name",
        "chain/turns/07/02-acc-card-2-remark-desc",
        "chain/turns/07/03-acc-card-3-confirm",
    ]

    # 6. Single unified CLI: baseline vs experiment differ strictly by config flags
    rc_base = cli_main(
        [
            "run",
            "--tests-dir",
            str(TESTS_DIR),
            "--runs-dir",
            str(tmp_path),
            "--test-id",
            uncoded_id,
            "--label",
            "baseline",
            "--dry-run",
        ]
    )
    assert rc_base == 0
    out_base = json.loads(capsys.readouterr().out)
    assert out_base["manifest"]["label"] == "baseline"

    rc_exp = cli_main(
        [
            "run",
            "--tests-dir",
            str(TESTS_DIR),
            "--runs-dir",
            str(tmp_path),
            "--test-id",
            uncoded_id,
            "--label",
            "exp-temp-05",
            "--temperature",
            "0.5",
            "--dry-run",
        ]
    )
    assert rc_exp == 0
    out_exp = json.loads(capsys.readouterr().out)
    assert out_exp["manifest"]["label"] == "exp-temp-05"
    assert out_exp["manifest"]["seeds"] == out_base["manifest"]["seeds"]


def test_f03_t02_unknown_id_missing_input_and_missing_expected(tmp_path: Path) -> None:
    """F03-T02: Unknown ID creates no phantom leaf; missing input skips; missing expected ONLY executes & preserves hash/denom."""
    leaf_rel = "main/node-isolate/local/handle-choice/01-disk-usage"
    orig_hashes = load_inventory_hashes(TESTS_DIR)
    expected_orig_hash = orig_hashes[leaf_rel]

    # Build isolated copy of tests_dir with inventory.jsonl and two copies of the leaf
    copy_root = tmp_path / "tests_copy"
    copy_root.mkdir()
    shutil.copy2(TESTS_DIR / "inventory.jsonl", copy_root / "inventory.jsonl")

    # 1. Unknown test_id -> ZERO phantom leaves created, diagnostic emitted
    plan_unknown = select_eval_targets(
        EvalRunConfig(tests_dir=copy_root, test_ids=("does/not/exist/leaf",))
    )
    assert plan_unknown.targets == []
    assert any(d.code == "missing_package" for d in plan_unknown.diagnostics)

    # 2. Copy with MISSING input fixture -> skips execution with diagnostic reason
    dst_no_in = copy_root / leaf_rel
    shutil.copytree(TESTS_DIR / leaf_rel, dst_no_in)
    (dst_no_in / "fixtures" / "input.json").unlink()

    res_no_in = execute_eval_run(
        EvalRunConfig(
            tests_dir=copy_root,
            runs_dir=tmp_path / "runs_no_in",
            prompts_dir=PROMPTS_DIR,
            mode="node-isolate",
            test_ids=(leaf_rel,),
            repeats=1,
            run_id="t02-missing-input",
        ),
        attempt_client_factory=lambda tid, rep, prof: _CandidateStubClient([]),
    )
    obs_no_in_path = Path(res_no_in["run_dir"]) / "observations.jsonl"
    obs_no_in = [json.loads(line) for line in obs_no_in_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(obs_no_in) == 1
    assert obs_no_in[0]["skipped"] is True
    assert obs_no_in[0]["test_hash"] == expected_orig_hash
    assert obs_no_in[0]["new_events"] == []

    # 3. Copy with confirmed input and ONLY ONE missing expected fixture -> STILL EXECUTES!
    #    Preserves original inventory.jsonl test_hash, saves observations, evaluates independent checks
    #    (fmt-json, fmt-schema, and intact metric-local-handle-choice), keeps denominator, marks ONLY
    #    dependent local-handle-args incomplete (model_error=False)!
    copy_root2 = tmp_path / "tests_copy_exp"
    copy_root2.mkdir()
    shutil.copy2(TESTS_DIR / "inventory.jsonl", copy_root2 / "inventory.jsonl")
    dst_no_exp = copy_root2 / leaf_rel
    shutil.copytree(TESTS_DIR / leaf_rel, dst_no_exp)
    (dst_no_exp / "fixtures" / "metric-local-handle-args.json").unlink()

    def _mr1e_scripted_factory(tid: str, rep: int, prof: Any) -> _CandidateStubClient:
        return _CandidateStubClient(
            [
                build_scripted_tool_reply(
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
                    call_id="c-vol-1",
                ),
                build_scripted_tool_reply("answer", {"text": "Все три тома проверены."}, call_id="c-ans-1"),
            ]
        )

    res_no_exp = execute_eval_run(
        EvalRunConfig(
            tests_dir=copy_root2,
            runs_dir=tmp_path / "runs_no_exp",
            prompts_dir=PROMPTS_DIR,
            mode="node-isolate",
            test_ids=(leaf_rel,),
            repeats=1,
            run_id="t02-missing-expected",
        ),
        attempt_client_factory=_mr1e_scripted_factory,
    )
    obs_exp_path = Path(res_no_exp["run_dir"]) / "observations.jsonl"
    obs_exp = [json.loads(line) for line in obs_exp_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(obs_exp) == 1
    assert obs_exp[0].get("skipped") is not True
    # Preserves ORIGINAL test_hash from inventory.jsonl (not fabricated!)
    assert obs_exp[0]["test_hash"] == expected_orig_hash
    # Saved real journal events
    assert len(obs_exp[0]["new_events"]) >= 4
    # Independent intact check (local-handle-choice) & format checks evaluated!
    assert obs_exp[0]["rb_results"]["local-handle-choice"]["status"] == "pass"
    assert res_no_exp["summary"]["format_metrics"]["fmt-json"]["value"] == 1.0
    assert res_no_exp["summary"]["format_metrics"]["fmt-schema"]["value"] == 1.0
    # Dependent check (local-handle-args) marked incomplete (NOT model error!) & denominator preserved (=1)!
    assert obs_exp[0]["rb_results"]["local-handle-args"]["status"] == "incomplete"
    assert obs_exp[0]["rb_results"]["local-handle-args"]["model_error"] is False
    assert res_no_exp["summary"]["primary_metrics"]["local-handle-args"]["denominator"] == 1
    assert res_no_exp["summary"]["primary_metrics"]["local-handle-args"]["evaluated"] == 0
    assert res_no_exp["summary"]["primary_metrics"]["local-handle-args"]["value"] is None


@pytest.mark.asyncio
async def test_f03_t03_node_isolate_production_path_and_i06_queue(tmp_path: Path) -> None:
    """F03-T03: Production local agent node-isolate preserves period/warnings/truncated + fixture tagging; strict I06 queue."""
    # Part A: Production node-isolate on MR-1e answer-from-return with custom warnings + truncated=True
    leaf_rel = "main/node-isolate/local/answer-from-return/01-disk-usage"
    pkg = load_test_package(TESTS_DIR, leaf_rel)
    variant = pkg.variants["default"]
    assert variant.input_data is not None

    # Enrich fixture return with explicit non-empty warnings & truncated=True to test verbatim H-wire propagation!
    variant.input_data["tool_calls"][0]["result"]["warnings"] = ["Покрытие неполное: пропущен 1 том."]
    variant.input_data["tool_calls"][0]["result"]["truncated"] = True

    role_prompts, role_hashes = load_role_prompts(PROMPTS_DIR)
    fake_candidate = _CandidateStubClient(
        [
            build_scripted_tool_reply(
                "answer",
                {"text": "Сводка по трём томам: /, /var/lib/postgresql (81%, 90G), /backup."},
                call_id="cand-ans-1",
            )
        ]
    )
    fake_judge = FakeJudgeClient(
        [
            (
                "1. выполнен — все три тома переданы.\n"
                "2. выполнен — значения и единицы верны.\n"
                "3. выполнен — причины не выдуманы.\n"
                "Итог по рубрике: зачёт"
            )
        ]
    )

    # Notice: is_scripted_model=False models a REAL candidate model receiving a fixture H handle return!
    res = await run_node_isolate_variant(
        pkg=pkg,
        variant=variant,
        repeat=1,
        attempt_client=fake_candidate,
        context_gate=PermissiveContextGate(),
        role_prompts=role_prompts,
        role_prompt_hashes=role_hashes,
        judge_client=fake_judge,
        is_scripted_model=False,
    )

    # Verify adapter ModelInput preserved period, warnings, and truncated verbatim via Observation.wire()!
    assert len(res.model_inputs) == 1
    tool_msgs = [m for m in res.model_inputs[0].messages if m.type == "tool"]
    assert len(tool_msgs) == 1
    wire_payload = json.loads(str(tool_msgs[0].content))
    assert wire_payload["period"] == {
        "start": "2026-10-08T14:20:00+03:00",
        "end": "2026-10-27T10:00:00+03:00",
    }
    assert wire_payload["warnings"] == ["Покрытие неполное: пропущен 1 том."]
    assert wire_payload["truncated"] is True

    # Verify JournalStore has BOTH pre-seeded fixture handle return (is_fixture=True) AND
    # candidate model reply + dispatcher tool.finished (is_fixture=False), with ZERO SSH calls!
    assert any(e.kind == "tool.finished" and e.is_fixture is True and e.fixture_ref for e in res.prior_events)
    assert any(e.kind == "model.finished" and e.is_fixture is False for e in res.new_events)
    assert any(e.kind == "tool.finished" and e.payload.get("name") == "answer" and e.is_fixture is False for e in res.new_events)
    assert res.format_report.candidate_denominator == 1
    assert res.format_report.fmt_json_value == 1.0
    assert res.format_report.fmt_schema_value == 1.0
    assert res.judge_results["judge-local-answer"].status == "pass"

    # Part B: Strict I06 scripted model queue in system mode
    servers = project_orchestrator_servers(
        [
            {
                "server-name": "srv-1c",
                "ip": "10.0.1.12",
                "user": "evalbot",
                "tags": ["host"],
                "short-desc": "Сервер 1С",
                "tags-short-desc": {"host": "Ubuntu"},
            }
        ]
    )

    def _make_work_state() -> WorkGraphState:
        return WorkGraphState(
            thread_id="sys-sess",
            initial_prompt="Что с сервером?",
            initial_prompt_received_at="2026-10-27T10:00:00+03:00",
            servers=servers,
            quotas=OrchestratorQuotas(ask_user_remaining=7),
        )

    # B1: Extra attempt past queue exhaustion -> FAILS system check via Group I I06 ScriptedAttemptClient!
    prov_exh = ScriptedProvenance(
        leaf_version="0.5",
        fixture_ref="fixtures/input.json",
        test_id="sys/exhaust",
        test_hash="a" * 64,
        variant="default",
    )
    q_exhaust = ScriptedAttemptClient(
        [build_scripted_tool_reply("ask-user", {"question": "Уточните"}, call_id="q1")],
        provenance=prov_exh,
    )
    out_exh, evs_exh, fmt_exh = await run_system_i06_scenario(
        test_id="sys/exhaust",
        test_hash="a" * 64,
        variant="default",
        repeat=1,
        role="orchestrator",
        state=_make_work_state(),
        instruction=role_prompts["orchestrator"],
        scripted_client=q_exhaust,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=2,  # requests 2 turns from a 1-item queue!
    )
    assert out_exh.status == "fail"
    assert out_exh.reason is not None and "exhausted" in out_exh.reason
    assert q_exhaust.http_requests_count == 0
    # Scripted model turns are tagged is_fixture=True with lossless ScriptedProvenance & EXCLUDED from candidate format!
    model_evs = [e for e in evs_exh if e.kind in ("model.started", "model.finished")]
    assert model_evs and all(e.is_fixture is True for e in model_evs)
    assert all(e.fixture_ref is not None for e in model_evs)
    parsed_prov = ScriptedProvenance.from_fixture_ref(str(model_evs[0].fixture_ref))
    assert parsed_prov is not None
    assert parsed_prov.test_id == "sys/exhaust" and parsed_prov.leaf_version == "0.5"
    assert fmt_exh.candidate_denominator == 0
    assert len(fmt_exh.scripted_records) == 1

    # B2: Leftover unconsumed queue item at end of test -> FAILS system check via assert_complete()!
    q_leftover = ScriptedAttemptClient(
        [
            build_scripted_tool_reply("ask-user", {"question": "Вопрос 1"}, call_id="q1"),
            build_scripted_tool_reply("ask-user", {"question": "Лишний неиспользованный"}, call_id="q2"),
        ],
        leaf_version="0.5",
        fixture_ref="sys:leftover",
    )
    out_left, _, _ = await run_system_i06_scenario(
        test_id="sys/leftover",
        test_hash="b" * 64,
        variant="default",
        repeat=1,
        role="orchestrator",
        state=_make_work_state(),
        instruction=role_prompts["orchestrator"],
        scripted_client=q_leftover,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
    )
    assert out_left.status == "fail"
    assert out_left.reason is not None and "unconsumed" in out_left.reason

    # B3: Preflight refusal (context_overflow) does NOT consume queue items!
    q_preflight = ScriptedAttemptClient(
        [make_scripted_failure("network", "net", elapsed_ns=10), build_scripted_tool_reply("answer-user", {"text": "ok"})],
        config=ModelConfig(model="scripted-i06", seed=1),
        leaf_version="0.5",
        fixture_ref="sys:preflight",
    )
    overflow_gate = PermissiveContextGate(num_ctx=100, num_predict=50, token_counter=lambda _: 999)
    out_pf, evs_pf, fmt_pf = await run_system_i06_scenario(
        test_id="sys/preflight",
        test_hash="c" * 64,
        variant="default",
        repeat=1,
        role="orchestrator",
        state=_make_work_state(),
        instruction=role_prompts["orchestrator"],
        scripted_client=q_preflight,
        context_gate=overflow_gate,
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
    )
    assert q_preflight.remaining == 2  # NOT consumed on NotSent!
    assert any(e.kind == "model.preflight" and e.payload.get("sent") is False for e in evs_pf)
    assert fmt_pf.candidate_denominator == 0
    assert out_pf.status == "fail"  # leftover items remain unconsumed

    # B4: check_eval_variant_ready pre-start check returns incomplete with 0 calls on damaged system package
    missing_sys_pkg = load_test_package(TESTS_DIR, "does/not/exist/sys")
    readiness = check_eval_variant_ready(missing_sys_pkg, "default", leaf_version="0.5")
    assert readiness.status == "incomplete" and readiness.model_error is False
    out_miss, evs_miss, _ = await run_system_i06_scenario(
        test_id="does/not/exist/sys",
        test_hash=None,
        variant="default",
        repeat=1,
        role="orchestrator",
        state=_make_work_state(),
        instruction=role_prompts["orchestrator"],
        scripted_client=ScriptedAttemptClient([], leaf_version="0.5", fixture_ref="sys:missing"),
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=1,
        loaded_package=missing_sys_pkg,
    )
    assert out_miss.status == "incomplete"
    assert evs_miss == []


class _ControlSessionDriver:
    """Deterministic control-event session driver for F03-T04 tests."""

    def __init__(self, snapshots: list[LiveSessionSnapshot]) -> None:
        self._snapshots = list(snapshots)
        self._idx = 0
        self.received: list[dict[str, Any]] = []

    async def get_snapshot(self, session_id: str) -> LiveSessionSnapshot:
        return self._snapshots[min(self._idx, len(self._snapshots) - 1)]

    async def send_input(
        self,
        session_id: str,
        *,
        command_id: str,
        kind: str,
        wait_id: str,
        text: str | None = None,
    ) -> None:
        self.received.append(
            {"session_id": session_id, "command_id": command_id, "kind": kind, "wait_id": wait_id, "text": text}
        )
        self._idx += 1

    async def open_new_session(self, mode: str) -> str:
        return f"new-{mode}-sess"


@pytest.mark.asyncio
async def test_f03_t04_scripted_user_e2e_chain05_chain07_and_breaks() -> None:
    """F03-T04: e2e question reply, chain/05 fresh pending.id after message, chain/07 card rev 1/2/3, stale/closed breaks."""
    # 1. E2E with question: reply addressed strictly to current question wait_id
    drv_q = _ControlSessionDriver(
        [
            LiveSessionSnapshot(
                session_id="e2e-q",
                pending_id="w-q-1",
                pending_kind="question",
                pending_allows=("reply", "stop"),
                closed_reason=None,
                events=({"seq": 1, "data": {"type": "question", "wait_id": "w-q-1", "text": "Какой сервер?"}},),
            )
        ]
    )
    res_q = await ScriptedUserDriver(drv_q).execute_turns(
        initial_session_id="e2e-q",
        turns=[
            {
                "test_id": "main/e2e/clarify/01",
                "variant": "default",
                "script": [{"wait": {"event": "question"}, "reply": {"kind": "reply", "text": "на сервере 1С"}}],
            }
        ],
    )
    assert res_q.ok is True
    assert len(drv_q.received) == 1
    assert drv_q.received[0]["kind"] == "reply" and drv_q.received[0]["wait_id"] == "w-q-1"

    # 2. chain/05: prompt -> message -> fresh pending.id -> second prompt
    drv_c5 = _ControlSessionDriver(
        [
            LiveSessionSnapshot(
                session_id="sess-c5",
                pending_id="w-prompt-1",
                pending_kind="prompt",
                pending_allows=("prompt",),
                closed_reason=None,
                events=(),
            ),
            LiveSessionSnapshot(
                session_id="sess-c5",
                pending_id="w-prompt-2",  # FRESH pending.id after message!
                pending_kind="prompt",
                pending_allows=("prompt",),
                closed_reason=None,
                events=({"seq": 2, "data": {"type": "message", "speaker": "assistant", "text": "CPU srv-1c за сутки."}},),
            ),
        ]
    )
    res_c5 = await ScriptedUserDriver(drv_c5).execute_turns(
        initial_session_id="sess-c5",
        turns=[
            {
                "test_id": "chain/turns/05/01-cpu-day-1c",
                "variant": "default",
                "script": [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "Какая нагрузка на сервере 1С за сутки?"}}],
            },
            {
                "test_id": "chain/turns/05/02-cpu-week-web",
                "variant": "default",
                "script": [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "а за неделю и на сервере сайта?"}}],
            },
        ],
    )
    assert res_c5.ok is True
    assert [c["wait_id"] for c in drv_c5.received] == ["w-prompt-1", "w-prompt-2"]

    # 3. chain/07: card revision 1 (remark) -> revision 2 (remark) -> revision 3 (confirm)
    drv_c7 = _ControlSessionDriver(
        [
            LiveSessionSnapshot(
                session_id="sess-c7",
                pending_id="w-card-1",
                pending_kind="card",
                pending_allows=("remark", "confirm", "decline"),
                closed_reason=None,
                events=({"seq": 1, "data": {"type": "card", "wait_id": "w-card-1", "revision": 1}},),
            ),
            LiveSessionSnapshot(
                session_id="sess-c7",
                pending_id="w-card-2",
                pending_kind="card",
                pending_allows=("remark", "confirm", "decline"),
                closed_reason=None,
                events=({"seq": 2, "data": {"type": "card", "wait_id": "w-card-2", "revision": 2}},),
            ),
            LiveSessionSnapshot(
                session_id="sess-c7",
                pending_id="w-card-3",
                pending_kind="card",
                pending_allows=("remark", "confirm", "decline"),
                closed_reason=None,
                events=({"seq": 3, "data": {"type": "card", "wait_id": "w-card-3", "revision": 3}},),
            ),
        ]
    )
    c7_turns = [
        {"test_id": "chain/turns/07/01", "variant": "default", "script": [{"wait": {"event": "card", "revision": 1}, "reply": {"kind": "remark", "text": "Назови его «Сервер обмена»."}}]},
        {"test_id": "chain/turns/07/02", "variant": "default", "script": [{"wait": {"event": "card", "revision": 2}, "reply": {"kind": "remark", "text": "Укажи описание."}}]},
        {"test_id": "chain/turns/07/03", "variant": "default", "script": [{"wait": {"event": "card", "revision": 3}, "reply": {"kind": "confirm"}}]},
    ]
    res_c7 = await ScriptedUserDriver(drv_c7).execute_turns(initial_session_id="sess-c7", turns=c7_turns)
    assert res_c7.ok is True
    assert [(c["kind"], c["wait_id"]) for c in drv_c7.received] == [
        ("remark", "w-card-1"),
        ("remark", "w-card-2"),
        ("confirm", "w-card-3"),
    ]
    assert [cmd.matched_revision for cmd in res_c7.sent_commands] == [1, 2, 3]

    # 4. Stale card revision (turn 2 expects revision 2, session shows stale revision 1) -> HALT without sending!
    drv_stale = _ControlSessionDriver(
        [
            LiveSessionSnapshot(
                session_id="sess-stale",
                pending_id="w-card-1",
                pending_kind="card",
                pending_allows=("remark", "confirm", "decline"),
                closed_reason=None,
                events=({"seq": 1, "data": {"type": "card", "wait_id": "w-card-1", "revision": 1}},),
            ),
            LiveSessionSnapshot(
                session_id="sess-stale",
                pending_id="w-card-stale",
                pending_kind="card",
                pending_allows=("remark", "confirm", "decline"),
                closed_reason=None,
                events=({"seq": 2, "data": {"type": "card", "wait_id": "w-card-stale", "revision": 1}},),
            ),
        ]
    )
    res_stale = await ScriptedUserDriver(drv_stale).execute_turns(initial_session_id="sess-stale", turns=c7_turns)
    assert res_stale.ok is False
    assert len(drv_stale.received) == 1  # Turn 2 and Turn 3 inputs were NOT sent!
    assert res_stale.break_point is not None
    assert res_stale.break_point.turn_index == 1
    assert res_stale.break_point.observed_card_revision == 1
    assert "stale_or_mismatched_card_revision" in res_stale.break_point.reason

    # 5. Closed chat before next turn -> HALT without sending!
    drv_closed = _ControlSessionDriver(
        [
            LiveSessionSnapshot(
                session_id="sess-closed",
                pending_id="w-p-1",
                pending_kind="prompt",
                pending_allows=("prompt",),
                closed_reason=None,
            ),
            LiveSessionSnapshot(
                session_id="sess-closed",
                pending_id=None,
                pending_kind=None,
                pending_allows=(),
                closed_reason="answer_limit",
            ),
        ]
    )
    res_closed = await ScriptedUserDriver(drv_closed).execute_turns(
        initial_session_id="sess-closed",
        turns=[
            {"test_id": "t1", "variant": "default", "script": [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "q1"}}]},
            {"test_id": "t2", "variant": "default", "script": [{"wait": {"allows": "prompt"}, "reply": {"kind": "prompt", "text": "q2"}}]},
        ],
    )
    assert res_closed.ok is False
    assert len(drv_closed.received) == 1  # Second prompt NOT sent!
    assert res_closed.break_point is not None
    assert res_closed.break_point.observed_closed_reason == "answer_limit"
    assert res_closed.break_point.reason == "session_closed:answer_limit"


def test_run_artifacts_manifest_observations_and_recompute_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Inv 5: Reproducible runs/<id>/ manifest (5-part RD-001 judge, seeds, hashes), observations & stand-free recompute."""
    tid = "main/node-isolate/local/handle-choice/01-disk-usage"
    assert compute_seed(tid, 1) == compute_seed(tid, 1)
    assert compute_seed(tid, 1) != compute_seed(tid, 2)

    def _factory(test_id: str, rep: int, prof: Any) -> _CandidateStubClient:
        return _CandidateStubClient(
            [
                build_scripted_tool_reply(
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-08T14:20:00+03:00", "end": "2026-10-27T10:00:00+03:00"}},
                    call_id=f"c-vol-r{rep}",
                ),
                build_scripted_tool_reply("answer", {"text": "Готово."}, call_id=f"c-ans-r{rep}"),
            ]
        )

    res = execute_eval_run(
        EvalRunConfig(
            tests_dir=TESTS_DIR,
            runs_dir=tmp_path,
            prompts_dir=PROMPTS_DIR,
            mode="node-isolate",
            test_ids=(tid,),
            repeats=2,
            run_id="inv5-repro",
            label="baseline",
        ),
        attempt_client_factory=_factory,
        judge_client=FakeJudgeClient(),
    )
    run_dir = Path(res["run_dir"])
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))

    # Verify exact 5-part RD-001 judge config & hashes in manifest
    assert manifest["judge"]["provider"] == JUDGE_PROVIDER
    assert manifest["judge"]["model"] == JUDGE_MODEL
    assert manifest["judge"]["model_reasoning_effort"] == JUDGE_REASONING_EFFORT
    assert manifest["judge"]["codex_cli_version"] is not None
    assert manifest["judge"]["instruction_sha256"]
    assert len(manifest["judge"]["rubric_hashes"]) == 12
    assert manifest["seeds"][tid]["1"] == compute_seed(tid, 1)
    assert manifest["seeds"][tid]["2"] == compute_seed(tid, 2)
    assert len(manifest["role_prompt_hashes"]) == 4

    assert summary["primary_metrics"]["local-handle-choice"]["numerator"] == 2
    assert summary["primary_metrics"]["local-handle-choice"]["denominator"] == 2
    assert summary["primary_metrics"]["local-handle-args"]["value"] == 1.0
    assert summary["format_metrics"]["fmt-json"]["denominator"] == 4
    assert summary["format_metrics"]["fmt-json"]["value"] == 1.0

    # Recompute strictly from manifest + observations via CLI `score`
    recomputed = recompute_run_summary(run_dir, write=False)
    assert recomputed["primary_metrics"] == summary["primary_metrics"]
    assert recomputed["format_metrics"] == summary["format_metrics"]

    rc = cli_main(["score", str(run_dir), "--no-write"])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["primary_metrics"]["local-handle-choice"]["value"] == 1.0


@pytest.mark.asyncio
async def test_all_four_roles_node_isolate_production_dispatch() -> None:
    """Verify orchestrator, local, inspector, and curator all run through production A/H/I/U node-isolate."""
    role_prompts, role_hashes = load_role_prompts(PROMPTS_DIR)
    cases = [
        (
            "main/node-isolate/orchestrator/delegated/01-disk-usage-1c",
            [build_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Проверь заполненность всех томов."})],
            "orch-agent-choice",
        ),
        (
            "init/node-isolate/inspector/filled/01-srv-1c",
            [
                build_scripted_tool_reply(
                    "submit",
                    {
                        "tags": ["host", "web", "unsupported:1c", "unsupported:db"],
                        "full-desc": "Сервер 1С компании на Ubuntu 22.04.4.",
                        "tags-full-desc": {
                            "host": "Тома: / 98 ГБ, /var/lib/postgresql 492 ГБ, /backup 980 ГБ; /backup/pg.",
                            "web": "apache2 порт 8080, /buh/hs/price.",
                            "unsupported:1c": "Кластер 1С 8.3.24.",
                            "unsupported:db": "PostgreSQL 16.",
                        },
                    },
                )
            ],
            "insp-fields",
        ),
        (
            "init/node-isolate/curator/summary/01-srv-1c-from-artifact",
            [
                build_scripted_tool_reply(
                    "confirmation",
                    {
                        "server-name": "Сервер 1С",
                        "short-desc": "Сервер 1С с Бухгалтерией и ЗУП на PostgreSQL и обменом с сайтом.",
                        "tags-short-desc": {
                            "host": "Ubuntu 22.04, 8 vCPU, 32 ГБ ОЗУ, тома и бэкапы.",
                            "web/apache": "Публикация 1С через Apache на порту 8080.",
                            "unsupported:1c": "Обнаружен кластер 1С, прикладное чтение недоступно.",
                            "unsupported:db": "Обнаружена СУБД PostgreSQL, прикладное чтение недоступно.",
                        },
                    },
                )
            ],
            "cur-conflict",
        ),
    ]
    for tid, replies, expected_metric in cases:
        pkg = load_test_package(TESTS_DIR, tid)
        res = await run_node_isolate_variant(
            pkg=pkg,
            variant=pkg.variants["default"],
            repeat=1,
            attempt_client=_CandidateStubClient(replies),
            context_gate=PermissiveContextGate(),
            role_prompts=role_prompts,
            role_prompt_hashes=role_hashes,
        )
        assert res.format_report.candidate_denominator == 1
        assert res.format_report.fmt_json_value == 1.0
        assert res.format_report.fmt_schema_value == 1.0
        assert res.rb_results[expected_metric].status == "pass"


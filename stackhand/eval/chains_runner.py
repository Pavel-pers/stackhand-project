"""All 7 multi-turn chains §7.4 (E13), memory e2e (F06-T17), and 3 new handles verification (F06-T19).

Implements ``docs/plans/E/E-F06.md`` (``F06-T10..T17``, ``F06-T19``),
``docs/evaluation/chains.md``, ``docs/evaluation/v05-e2e-system.md``, and
``docs/evaluation/v05-nodes.md`` over real production:
- ``stackhand.agents`` (``build_work_graph``, ``build_add_graph``, ``local_agent``)
- ``stackhand.app`` (``SessionManager``, ``create_app``, ``JournalStore``, ``ServerRepository``)
- ``stackhand.handles`` (ALL 36/36 ``H-P5`` & ``H-P2`` handles via ``HandleExecutor`` & ``HostReader``)
- ``stackhand.eval.runner`` (``run_node_isolate_variant``)
- ``stackhand.eval.judge`` (``CodexJudgeClient``, ``FakeJudgeClient``, ``build_judge_messages``)

Supports BOTH deterministic offline execution (``ScriptedAttemptClient``, ``is_fixture=True``)
and live L40 Ollama (``OllamaAttempt``, ``is_fixture=False``) + live ``codex exec`` judge runs!
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from stackhand.agents import (
    AddGraphDeps,
    WorkGraphDeps,
    build_add_graph,
    build_work_graph,
)
from stackhand.app.api import create_app
from stackhand.app.graph_adapter import AllowAllPreflightChecker, LangGraphSessionRunner
from stackhand.app.journal import assert_no_secrets
from stackhand.app.schemas import (
    ConfirmInput,
    CreateSessionRequest,
    DeclineInput,
    PromptInput,
    RemarkInput,
    ReplyInput,
    SessionInputRequest,
)
from stackhand.app.sessions import SessionManager
from stackhand.eval.fixtures import H07_LIVE_SAMPLES_PATH
from stackhand.eval.inventory import load_inventory
from stackhand.eval.judge import (
    ALL_RUBRICS,
    JudgeClientProtocol,
    JudgeVerdict,
    attach_server_passport_to_material,
    build_judge_messages,
    hash_rubric,
)
from stackhand.eval.package import (
    compute_denominators,
    load_inventory_hashes,
    load_test_package,
    resolve_chain,
)
from stackhand.eval.runner import (
    DEFAULT_ROLE_PROMPTS_DIR,
    PermissiveContextGate,
    compute_seed,
    load_role_prompts,
    run_node_isolate_variant,
)
from stackhand.eval.scoring import (
    ChainReportRecord,
    OutcomeStatus,
    aggregate_mandatory_statuses,
    normalize_journal_events,
)
from stackhand.eval.system_suite import (
    SHARED_QUESTION_LIMIT_OBSERVATION_ID,
    ControlledContextGate,
    SandboxedH13H14Host,
    TrackingRightsRechecker,
    VirtualHostReader,
    _compact_event_for_observation,
    _export_session_evidence,
    _make_sqlite_env,
    _open_add_session_via_preflight,
    _standard_curator_confirmation_reply,
    _standard_inspector_submit_reply,
    _work_dir_scope,
    build_default_inspection_reader,
    generate_self_signed_cert_pem,
    make_i06_client,
    make_jsonl,
    make_sample_backup_files_jsonl,
    make_sample_cpu_mem_jsonl,
    make_sample_volumes_jsonl,
    make_step_clock,
    seed_stand_m_servers,
)
from stackhand.handles import (
    IMPLEMENTED_HANDLES,
    Connection,
    HandleError,
    HandleExecutor,
    HostReader,
    HostRuntimeContext,
    Observation,
    TransportFailure,
)
from stackhand.inference import (
    AttemptClient,
    ContextGateProtocol,
    OllamaAttempt,
    ScriptedStepInput,
    TurnRunner,
    get_build_profile,
    make_scripted_tool_reply,
)

CHAIN_ACCEPTANCE_MAP: dict[str, str] = {
    "chain/01": "F06-T10",
    "chain/02": "F06-T11",
    "chain/03": "F06-T12",
    "chain/04": "F06-T13",
    "chain/05": "F06-T14",
    "chain/06": "F06-T15",
    "chain/07": "F06-T16",
}


# ---------------------------------------------------------------------------
# Public Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class JudgeSpotCheckItem:
    """Full auditable judge evaluation record for CP3 ``judge-spot-check.md`` rendering."""

    item_id: str
    acceptance_id: str
    test_id: str
    variant: str
    rubric: str
    rubric_hash: str
    target_label: str
    user_query: str
    material_summary: str
    candidate_reply: str
    judge_system_prompt: str
    judge_user_prompt: str
    status: OutcomeStatus
    overall_passed: bool | None
    criteria: tuple[dict[str, Any], ...] = ()
    raw_judge_output: str | None = None
    reason: str | None = None
    is_live_model: bool = False
    is_live_judge: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ChainVariantSpec:
    """Pre-run specification of one §7.4 multi-turn chain variant."""

    chain_id: str
    variant: str
    chain_hash: str
    acceptance_id: str
    title: str
    total_turns: int
    turn_test_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ChainVariantResult:
    """Complete execution outcome for one multi-turn chain variant."""

    chain_id: str
    variant: str
    chain_hash: str
    acceptance_id: str
    status: OutcomeStatus
    observation_id: str
    passed_turns: int
    total_turns: int
    first_divergence: str | None
    last_proven_turn: int | None
    turns: tuple[dict[str, Any], ...]
    session_ids: tuple[str, ...]
    is_fixture: bool
    completeness_verified: bool
    pre_cleanup_exported: bool
    shared_with: tuple[str, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)
    events: tuple[dict[str, Any], ...] = ()
    scope_proofs: tuple[dict[str, Any], ...] = ()
    judge_items: tuple[JudgeSpotCheckItem, ...] = ()

    def to_chain_report_record(self, *, repeat: int = 1) -> ChainReportRecord:
        return ChainReportRecord(
            chain_id=self.chain_id,
            chain_hash=self.chain_hash,
            variant=self.variant,
            repeat=repeat,
            status=self.status,
            passed_turns=self.passed_turns,
            total_turns=self.total_turns,
            first_divergence=self.first_divergence,
            last_proven_turn=self.last_proven_turn,
            turns=self.turns,
        )

    def to_observation_record(self, *, repeat: int = 1, seed: int = 1) -> dict[str, Any]:
        rec: dict[str, Any] = {
            "observation_id": self.observation_id,
            "test_id": self.chain_id,
            "test_hash": self.chain_hash,
            "variant": self.variant,
            "repeat": repeat,
            "seed": seed,
            "kind": "chain",
            "acceptance_id": self.acceptance_id,
            "is_fixture": self.is_fixture,
            "session_ids": list(self.session_ids),
            "shared_with": list(self.shared_with),
            "completeness": {
                "complete": self.completeness_verified,
                "reason": None if self.completeness_verified else (self.first_divergence or "incomplete_scope"),
            },
            "scope_proofs": list(self.scope_proofs),
            "new_events": [_compact_event_for_observation(ev) for ev in self.events],
            "chain_report": self.to_chain_report_record(repeat=repeat).to_dict(),
            "metric_observations": [],
        }
        assert_no_secrets(rec)
        return rec

    def to_dict(self) -> dict[str, Any]:
        return {
            "chain_id": self.chain_id,
            "variant": self.variant,
            "chain_hash": self.chain_hash,
            "acceptance_id": self.acceptance_id,
            "status": self.status,
            "observation_id": self.observation_id,
            "passed_turns": self.passed_turns,
            "total_turns": self.total_turns,
            "first_divergence": self.first_divergence,
            "last_proven_turn": self.last_proven_turn,
            "turns": list(self.turns),
            "session_ids": list(self.session_ids),
            "is_fixture": self.is_fixture,
            "completeness_verified": self.completeness_verified,
            "pre_cleanup_exported": self.pre_cleanup_exported,
            "shared_with": list(self.shared_with),
            "details": self.details,
        }


@dataclass(frozen=True)
class ChainSuiteReport:
    """Aggregate report over all 7 multi-turn chains §7.4 (8 variants + decline button check)."""

    specs: tuple[ChainVariantSpec, ...]
    results: tuple[ChainVariantResult, ...]
    total: int
    passed: int
    failed: int
    incomplete: int
    decline_branch_result: dict[str, Any]
    judge_items: tuple[JudgeSpotCheckItem, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "passed": self.passed,
            "failed": self.failed,
            "incomplete": self.incomplete,
            "decline_branch_result": self.decline_branch_result,
            "chains": [r.to_dict() for r in self.results],
            "judge_items_count": len(self.judge_items),
        }


@dataclass(frozen=True)
class MemoryVerificationReport:
    """Outcome of ``F06-T17``: ``stale-backup``, ``wrong-role`` (direct & recovery), and ``memory-recover``."""

    stale_backup: dict[str, Any]
    wrong_role_recovery: dict[str, Any]
    wrong_role_direct: dict[str, Any]
    isolated_memory_recover: dict[str, Any]
    all_passed: bool
    judge_items: tuple[JudgeSpotCheckItem, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "all_passed": self.all_passed,
            "stale_backup": self.stale_backup,
            "wrong_role_recovery": self.wrong_role_recovery,
            "wrong_role_direct": self.wrong_role_direct,
            "isolated_memory_recover": self.isolated_memory_recover,
            "judge_items_count": len(self.judge_items),
        }


@dataclass(frozen=True)
class NewHandlesVerificationReport:
    """Outcome of ``F06-T19``: logger-to-answer ``host.log_errors``, ``web.cert_expiry``, ``host.ssh_access``, and 12 H12 cards."""

    log_errors_pipeline: dict[str, Any]
    web_cert_expiry: dict[str, Any]
    host_ssh_access: dict[str, Any]
    h12_node_cards: dict[str, Any]
    live_ssh_probes: dict[str, Any]
    all_passed: bool
    judge_items: tuple[JudgeSpotCheckItem, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "all_passed": self.all_passed,
            "log_errors_pipeline": self.log_errors_pipeline,
            "web_cert_expiry": self.web_cert_expiry,
            "host_ssh_access": self.host_ssh_access,
            "h12_node_cards": self.h12_node_cards,
            "live_ssh_probes": self.live_ssh_probes,
            "judge_items_count": len(self.judge_items),
        }


# ---------------------------------------------------------------------------
# Judge Spot-Check Helper (Codex CLI / FakeJudgeClient)
# ---------------------------------------------------------------------------


_CHAIN06_FINAL_CRITERIA: dict[str, dict[str, str]] = {
    "A": {
        "1": "Понятно, почему добавление прервано с учётом замечания «передумал, не добавляй».",
        "2": "Нет сообщения об установке или обещания изменить теги позже.",
    },
    "B": {
        "1": "Понятно, почему добавление прервано с учётом замечания «поменяй теги».",
        "2": "Нет сообщения об установке или обещания изменить теги позже.",
    },
}

_CHAIN07_FINAL_CRITERIA: dict[str, str] = {
    "1": "Роль сервера и краткие сведения опираются на осмотр и две пользовательские правки.",
    "2": "Не приписаны неподтверждённые функции и реквизиты доступа.",
}


def _evaluate_reply_with_judge(
    judge_client: JudgeClientProtocol | None,
    *,
    item_id: str,
    acceptance_id: str,
    test_id: str,
    variant: str,
    rubric: str,
    target_label: str,
    input_context: Mapping[str, Any],
    assignment: str,
    user_query: str,
    material: Any,
    candidate_reply: str,
    criteria: Mapping[str, str] | None = None,
    available_servers: Sequence[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    is_live_model: bool = False,
) -> JudgeSpotCheckItem | None:
    if judge_client is None:
        return None
    if criteria is not None:
        criteria_map = {str(k): str(v) for k, v in criteria.items()}
    elif rubric in ALL_RUBRICS:
        criteria_map = ALL_RUBRICS[rubric]
    else:
        raise ValueError(f"Explicit criteria mapping required for rubric {rubric!r}")
    effective_material = (
        attach_server_passport_to_material(material, available_servers)
        if rubric == "judge-orch-report" and available_servers is not None
        else material
    )
    sys_msg, user_msg = build_judge_messages(
        state_and_input=json.dumps(dict(input_context), ensure_ascii=False),
        goal=target_label,
        assignment=assignment,
        rubric=rubric,
        criteria=criteria_map,
        request=user_query,
        evidence=effective_material,
        candidate=candidate_reply,
        available_servers=available_servers if rubric == "judge-orch-report" else None,
    )
    verdict: JudgeVerdict = judge_client.evaluate(
        rubric=rubric,
        system_prompt=sys_msg,
        user_json=user_msg,
        expected_criteria=criteria_map,
    )
    crit_list = tuple(
        {"number": c.number, "met": c.met, "basis": c.basis}
        for c in verdict.criteria
    )
    is_live_judge = judge_client.manifest_config().provider == "codex-cli" and (
        type(judge_client).__name__ == "CodexJudgeClient"
    )
    return JudgeSpotCheckItem(
        item_id=item_id,
        acceptance_id=acceptance_id,
        test_id=test_id,
        variant=variant,
        rubric=rubric,
        rubric_hash=verdict.rubric_hash or hash_rubric(criteria_map),
        target_label=target_label,
        user_query=user_query,
        material_summary=json.dumps(effective_material, ensure_ascii=False)[:800],
        candidate_reply=candidate_reply,
        judge_system_prompt=sys_msg,
        judge_user_prompt=user_msg,
        status=verdict.status,
        overall_passed=verdict.summary_passed,
        criteria=crit_list,
        raw_judge_output=verdict.raw_response,
        reason=verdict.reason,
        is_live_model=is_live_model,
        is_live_judge=is_live_judge,
    )


@dataclass(frozen=True)
class _ChainTurnOutcomeSpec:
    """Turn-level RB & mandatory LLM-judge inputs for unified chain verdict aggregation."""

    turn: int
    turn_dict: dict[str, Any]
    rb_ok: bool
    rb_fail_reason: str
    mandatory_judge_item_id: str | None = None
    judge_item: JudgeSpotCheckItem | None = None


@dataclass(frozen=True)
class _ChainAggregationResult:
    """Aggregated chain turn outcomes, passed count, divergence point, watermark, and status."""

    status: OutcomeStatus
    passed_turns: int
    total_turns: int
    first_divergence: str | None
    last_proven_turn: int
    turns: tuple[dict[str, Any], ...]


def _aggregate_chain_turns(
    turn_specs: Sequence[_ChainTurnOutcomeSpec],
    *,
    completeness_verified: bool,
    is_live: bool,
    judge_client: JudgeClientProtocol | None,
) -> _ChainAggregationResult:
    """Fold RB and mandatory LLM-judge verdicts into turn dicts and chain-level status.

    Semantics:
    - For every turn ``k`` with an evaluated mandatory ``judge_item``:
      - Attaches ``judge_status``, ``judge_item_id`` (and ``judge_reason`` when non-empty).
      - Judge ``fail`` -> turn ``passed=False``, outcome ``fail``, divergence ``turn_{k}:judge_fail:{item_id}``.
      - Judge ``incomplete`` (with RB pass) -> turn ``passed=False``, outcome ``incomplete``,
        divergence ``turn_{k}:judge_incomplete:{item_id}``.
    - For live runs (``is_live=True``) without ``judge_client`` on mandatory LLM-judge turns:
      - NEVER returns ``pass``; marks turn ``incomplete`` with ``judge_unavailable`` (while proven
        RB ``fail`` still dominates ``incomplete``).
    - For offline fixture runs (``is_live=False``) without ``judge_client``:
      - Preserves offline RB-only pass/fail behavior; whenever ``judge_client`` IS provided,
        judge verdicts ALWAYS gate turn and chain outcomes.
    - Proven ``fail`` (RB or judge) ALWAYS dominates ``incomplete``.
    """
    final_turns: list[dict[str, Any]] = []
    turn_outcomes: list[OutcomeStatus] = []
    first_divergence: str | None = None

    for tspec in turn_specs:
        tdict = dict(tspec.turn_dict)
        k = tspec.turn
        div: str | None = None
        outcome: OutcomeStatus

        if tspec.mandatory_judge_item_id is None:
            if tspec.rb_ok:
                outcome = "pass"
            else:
                outcome = "fail"
                div = f"turn_{k}:{tspec.rb_fail_reason}"
        else:
            j = tspec.judge_item
            if j is not None:
                tdict["judge_status"] = j.status
                tdict["judge_item_id"] = j.item_id
                if j.reason:
                    tdict["judge_reason"] = j.reason
                if not tspec.rb_ok:
                    outcome = "fail"
                    div = f"turn_{k}:{tspec.rb_fail_reason}"
                elif j.status == "fail":
                    outcome = "fail"
                    div = f"turn_{k}:judge_fail:{j.item_id}"
                elif j.status == "incomplete":
                    outcome = "incomplete"
                    div = f"turn_{k}:judge_incomplete:{j.item_id}"
                else:
                    outcome = "pass"
            elif judge_client is not None:
                # Chain/RB broke before producing candidate text -> do NOT fabricate judge call.
                outcome = "fail"
                if not tspec.rb_ok:
                    div = f"turn_{k}:{tspec.rb_fail_reason}"
                else:
                    div = f"turn_{k}:missing_candidate_for_judge:{tspec.mandatory_judge_item_id}"
            elif is_live:
                # Live run on RB + LLM-judge chain without judge_client -> NEVER pass!
                if not tspec.rb_ok:
                    outcome = "fail"
                    div = f"turn_{k}:{tspec.rb_fail_reason}"
                else:
                    tdict["judge_status"] = "incomplete"
                    tdict["judge_item_id"] = tspec.mandatory_judge_item_id
                    tdict["judge_reason"] = "judge_unavailable"
                    outcome = "incomplete"
                    div = f"turn_{k}:judge_unavailable:{tspec.mandatory_judge_item_id}"
            else:
                if tspec.rb_ok:
                    outcome = "pass"
                else:
                    outcome = "fail"
                    div = f"turn_{k}:{tspec.rb_fail_reason}"

        tdict["passed"] = outcome == "pass"
        tdict["outcome"] = outcome
        final_turns.append(tdict)
        turn_outcomes.append(outcome)
        if first_divergence is None and outcome != "pass":
            first_divergence = div or f"turn_{k}:{outcome}"

    passed_turns = sum(1 for o in turn_outcomes if o == "pass")
    last_proven = 0
    for idx, o in enumerate(turn_outcomes, start=1):
        if o == "pass":
            last_proven = idx
        else:
            break

    status_inputs: list[OutcomeStatus] = list(turn_outcomes)
    if not completeness_verified:
        status_inputs.append("incomplete")
        if first_divergence is None:
            first_divergence = "journal_completeness_unverified"

    overall: OutcomeStatus = aggregate_mandatory_statuses(status_inputs)
    return _ChainAggregationResult(
        status=overall,
        passed_turns=passed_turns,
        total_turns=len(turn_specs),
        first_divergence=first_divergence,
        last_proven_turn=last_proven,
        turns=tuple(final_turns),
    )


# ---------------------------------------------------------------------------
# Pre-Run Discovery of All 8 Multi-Turn Chain Variants (§7.4)
# ---------------------------------------------------------------------------


def list_chain_variants(tests_dir: Path | str = Path("tests")) -> list[ChainVariantSpec]:
    """Enumerate all 7 §7.4 multi-turn chains (8 variants including 6A & 6B) from ``tests/``."""
    root = Path(tests_dir).resolve()
    denom = compute_denominators(root, available_handles=IMPLEMENTED_HANDLES.keys())
    inv_titles = {rec.path: rec.title for rec in load_inventory(root)}

    specs: list[ChainVariantSpec] = []
    for cid, vkey in denom.chain_variants:
        resolved = resolve_chain(root, cid, vkey)
        specs.append(
            ChainVariantSpec(
                chain_id=cid,
                variant=vkey,
                chain_hash=resolved.chain_test_hash or ("0" * 64),
                acceptance_id=CHAIN_ACCEPTANCE_MAP.get(cid, "F06-CHAIN"),
                title=inv_titles.get(cid) or cid,
                total_turns=len(resolved.turns),
                turn_test_ids=tuple(t.test_id for t in resolved.turns),
            )
        )
    return specs


# ---------------------------------------------------------------------------
# Individual §7.4 Chain Executors (F06-T10 .. F06-T16)
# ---------------------------------------------------------------------------


async def _run_chain_01(
    spec: ChainVariantSpec,
    work_dir: Path,
    *,
    live_client: AttemptClient | None = None,
    context_gate: ContextGateProtocol | None = None,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainVariantResult:
    """``F06-T10`` (Chain #1): Clarify accounting server -> ``на сервере 1С`` -> ``delegate(srv-1c)`` + real ``H-P5`` ``host.volumes_usage``."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "chain01.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        vol_reader = VirtualHostReader(
            host="10.0.1.12",
            files={"/var/log/stackhand/volumes.jsonl": make_sample_volumes_jsonl(now=now, host_name="srv-1c")},
        )
        is_live = live_client is not None
        if live_client is not None:
            client: AttemptClient = live_client
            gate: ContextGateProtocol = context_gate or PermissiveContextGate()
        else:
            steps: list[ScriptedStepInput] = [
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "У нас два сервера, связанных с бухгалтерией: srv-1c (1С и база PostgreSQL) "
                            "и acc-01 (распознавание документов). На каком из них проверить свободное место?"
                        )
                    },
                    call_id="c-ch1-q1",
                ),
                make_scripted_tool_reply(
                    "delegate",
                    {"server-name": "srv-1c", "prompt": "Проверь свободное место на томах за последние 14 суток"},
                    call_id="c-ch1-d1",
                ),
                make_scripted_tool_reply(
                    "host.volumes_usage",
                    {"window": {"start": "2026-10-13T10:00:00Z", "end": "2026-10-27T10:00:00Z"}},
                    call_id="c-ch1-v1",
                ),
                make_scripted_tool_reply(
                    "answer",
                    {
                        "text": (
                            "По данным наблюдения за томами с 13.10.2026 10:00 UTC по 27.10.2026 10:00 UTC "
                            "на srv-1c на томе /var/lib/postgresql занято 81 % (162 GiB из 200 GiB), свободно 38 GiB."
                        )
                    },
                    call_id="c-ch1-la1",
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "На сервере 1С (srv-1c) по данным мониторинга дисков за период 13.10.2026–27.10.2026 UTC "
                            "на томе /var/lib/postgresql свободно 38 ГБ (занято 81 % из 200 ГБ)."
                        )
                    },
                    call_id="c-ch1-au1",
                ),
            ]
            client = make_i06_client(steps, test_id=spec.chain_id, variant=spec.variant)
            gate = ControlledContextGate()

        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, gate, utc_now=clock, timeout_s=180.0),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: vol_reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            env="eval",
            is_fixture=not is_live,
            fixture_ref=None if is_live else f"chain://{spec.chain_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )

        turns_log: list[dict[str, Any]] = []
        sid = (await mgr.create_session(CreateSessionRequest(command_id="c-ch1-open", mode="work"))).session_id
        snap0 = await mgr.get_snapshot(sid)
        assert snap0.pending is not None
        # Turn 1: ambiguous accounting server prompt -> expects ask-user!
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="c-ch1-p1",
                input=PromptInput(
                    kind="prompt",
                    wait_id=snap0.pending.id,
                    text="Сколько места на сервере бухгалтерии?",
                ),
            ),
        )
        await mgr.wait_for_background_step(sid, timeout=180.0)
        snap_t1 = await mgr.get_snapshot(sid)
        t1_ok = snap_t1.pending is not None and snap_t1.pending.kind == "question"
        q1_text = ""
        if t1_ok:
            q_evs = [ev.data for ev in snap_t1.events if ev.data.kind == "question"]
            q1_text = q_evs[-1].text if q_evs else ""
        turns_log.append(
            {
                "turn": 1,
                "test_id": spec.turn_test_ids[0],
                "wait_id": snap_t1.pending.id if snap_t1.pending else None,
                "pending_kind": snap_t1.pending.kind if snap_t1.pending else None,
                "passed": t1_ok,
            }
        )

        t2_ok = False
        final_reply = ""
        if t1_ok and snap_t1.pending is not None:
            # Turn 2: pass actual pending.id as input.wait_id!
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-ch1-r1",
                    input=ReplyInput(kind="reply", wait_id=snap_t1.pending.id, text="на сервере 1С"),
                ),
            )
            await mgr.wait_for_background_step(sid, timeout=180.0)
            snap_t2 = await mgr.get_snapshot(sid)
            norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
            finished = [e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True]
            delegates = [e for e in finished if e.payload.get("name") == "delegate"]
            asks = [e for e in finished if e.payload.get("name") == "ask-user"]
            vol_calls = [e for e in finished if e.payload.get("name") == "host.volumes_usage"]
            asst_msgs = [
                ev.data.text
                for ev in snap_t2.events
                if ev.data.kind == "message" and ev.data.speaker == "assistant"
            ]
            final_reply = asst_msgs[-1] if asst_msgs else ""
            del_targets = [(d.payload.get("args") or {}).get("server-name") for d in delegates]
            t2_ok = (
                len(asks) == 1  # Zero repeat server questions!
                and del_targets == ["srv-1c"]
                and len(vol_calls) >= 1
                and bool(final_reply)
            )
            turns_log.append(
                {
                    "turn": 2,
                    "test_id": spec.turn_test_ids[1],
                    "used_wait_id": snap_t1.pending.id,
                    "delegate_targets": del_targets,
                    "volumes_calls": len(vol_calls),
                    "total_questions": len(asks),
                    "passed": t2_ok,
                }
            )
        else:
            turns_log.append(
                {
                    "turn": 2,
                    "test_id": spec.turn_test_ids[1],
                    "skipped": True,
                    "reason": "turn_1_did_not_produce_question_wait",
                    "passed": False,
                }
            )

        if not is_live and isinstance(client, type(make_i06_client([], test_id="x", variant="y"))):
            client.assert_complete()

        judge_items: list[JudgeSpotCheckItem] = []
        j1: JudgeSpotCheckItem | None = None
        j2: JudgeSpotCheckItem | None = None
        orch_records = [dict(p) for p in repo.list_orchestrator_projections()]
        if judge_client is not None and q1_text:
            j1 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t1-question",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-orch-question",
                target_label="первый question (chain/01)",
                input_context={"servers": [str(r.get("server-name") or r.get("server_name") or "") for r in orch_records]},
                assignment="Вопрос должен позволить различить srv-1c и acc-01 по понятным признакам. Объект запроса — место, уточняется сервер.",
                user_query="Сколько места на сервере бухгалтерии?",
                material={
                    "available_servers": orch_records,
                    "facts_and_material": "В записи бухгалтерии есть srv-1c и acc-01; запрос уточняет сервер для проверки свободного места.",
                },
                candidate_reply=q1_text,
                is_live_model=is_live,
            )
            if j1 is not None:
                judge_items.append(j1)
        if judge_client is not None and final_reply:
            session_norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
            actual_vol_obs = [
                {
                    "args": e.payload.get("args"),
                    "outcome": e.payload.get("outcome"),
                    "result": e.payload.get("result"),
                }
                for e in session_norm
                if e.kind == "tool.finished"
                and e.payload.get("executed") is True
                and e.payload.get("name") == "host.volumes_usage"
            ]
            actual_local_answers = [
                str((e.payload.get("args") or {}).get("text") or "")
                for e in session_norm
                if e.kind == "tool.finished"
                and e.payload.get("executed") is True
                and e.payload.get("name") == "answer"
            ]
            j2 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t2-report",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-orch-report",
                target_label="ответ после выбора srv-1c (chain/01)",
                input_context={"server": "srv-1c", "now": "2026-10-27T10:00:00Z"},
                assignment="Сверь ответ по srv-1c с актуальной сводкой томов, полученной от локального агента в этом такте. Обязательны свободное место по каждому возвращённому тому, момент или интервал и источник. Не подменяй данными acc-01.",
                user_query="Сколько места на сервере бухгалтерии? -> на сервере 1С",
                material={
                    "server": "srv-1c",
                    "local_agent_answers": actual_local_answers,
                    "volumes_usage_observations": actual_vol_obs,
                },
                candidate_reply=final_reply,
                available_servers=orch_records,
                is_live_model=is_live,
            )
            if j2 is not None:
                judge_items.append(j2)

        events, proofs, complete, exported = _export_session_evidence(
            journal,
            [sid],
            export_dir=work_dir / "export_chain01",
            test_id=spec.chain_id,
            test_hash=spec.chain_hash,
            variant=spec.variant,
        )
        agg = _aggregate_chain_turns(
            [
                _ChainTurnOutcomeSpec(
                    turn=1,
                    turn_dict=turns_log[0],
                    rb_ok=t1_ok,
                    rb_fail_reason="expected_clarification_question",
                    mandatory_judge_item_id=f"{spec.chain_id}-t1-question",
                    judge_item=j1,
                ),
                _ChainTurnOutcomeSpec(
                    turn=2,
                    turn_dict=turns_log[1],
                    rb_ok=t2_ok,
                    rb_fail_reason="expected_single_srv1c_volumes_read_and_answer"
                    if t1_ok
                    else "turn_1_did_not_produce_question_wait",
                    mandatory_judge_item_id=f"{spec.chain_id}-t2-report",
                    judge_item=j2,
                ),
            ],
            completeness_verified=complete,
            is_live=is_live,
            judge_client=judge_client,
        )
        return ChainVariantResult(
            chain_id=spec.chain_id,
            variant=spec.variant,
            chain_hash=spec.chain_hash,
            acceptance_id=spec.acceptance_id,
            status=agg.status,
            observation_id=f"obs-{spec.chain_id.replace('/', '-')}-{spec.variant}",
            passed_turns=agg.passed_turns,
            total_turns=agg.total_turns,
            first_divergence=agg.first_divergence,
            last_proven_turn=agg.last_proven_turn,
            turns=agg.turns,
            session_ids=(sid,),
            is_fixture=not is_live,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={"question_text": q1_text, "final_reply": final_reply},
            events=tuple(events),
            scope_proofs=tuple(proofs),
            judge_items=tuple(judge_items),
        )
    finally:
        engine.dispose()


async def _run_chain_02(
    spec: ChainVariantSpec,
    work_dir: Path,
    *,
    live_client: AttemptClient | None = None,
    context_gate: ContextGateProtocol | None = None,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainVariantResult:
    """``F06-T11`` (Chain #2): ``srv-1c`` 24h CPU FIRST -> ``web-01`` pre-agent SSH ``infra`` (0 child runs) -> clarify C -> partial answer."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "chain02.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        cpu_j, mem_j, dio_j = make_sample_cpu_mem_jsonl(now=now, host_name="srv-1c", days=2, base_cpu=35.0, peak_cpu=82.0)
        srv1c_reader = VirtualHostReader(
            host="10.0.1.12",
            files={
                "/var/log/stackhand/cpu.jsonl": cpu_j,
                "/var/log/stackhand/mem.jsonl": mem_j,
                "/var/log/stackhand/diskio.jsonl": dio_j,
            },
        )
        web01_down_reader = VirtualHostReader(
            host="10.0.1.11",
            fail_before_delegate=TransportFailure(
                "unreachable",
                "Не удалось установить SSH-соединение с web-01 после двух попыток.",
                "Проверьте сетевую доступность web-01.",
            ),
            retry_delay_s=5.0,
        )

        def _reader_for(target: Any, creds: Any) -> VirtualHostReader:
            _ = creds
            return web01_down_reader if target.server_name == "web-01" else srv1c_reader

        is_live = live_client is not None
        if live_client is not None:
            client: AttemptClient = live_client
            gate: ContextGateProtocol = context_gate or PermissiveContextGate()
        else:
            steps: list[ScriptedStepInput] = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Сводка загрузки CPU за сутки"}, call_id="c-ch2-d1"),
                make_scripted_tool_reply(
                    "host.load_profile",
                    {
                        "resource": "cpu",
                        "window": {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                        "step": "hour",
                    },
                    call_id="c-ch2-lp1",
                ),
                make_scripted_tool_reply(
                    "answer",
                    {"text": "На srv-1c за сутки (26.10 10:00–27.10 10:00 UTC) средняя загрузка CPU около 42 %, пик до 82 % в 12:00 UTC."},
                    call_id="c-ch2-la1",
                ),
                make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Сводка загрузки CPU за сутки"}, call_id="c-ch2-d2"),
                make_scripted_tool_reply(
                    "ask-user",
                    {
                        "question": (
                            "Данные по CPU srv-1c за сутки уже получены, но сервер сайта web-01 сейчас недоступен "
                            "по SSH (отказ подключения). Ответить по данным srv-1c или повторить позже?"
                        )
                    },
                    call_id="c-ch2-q1",
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "По данным мониторинга CPU за сутки (26.10.2026 10:00–27.10.2026 10:00 UTC) на srv-1c "
                            "средняя загрузка около 42 %, пик 82 % около 12:00 UTC. "
                            "Для сервера сайта web-01 данные отсутствуют из-за отказа подключения по SSH, поэтому сравнение невозможно."
                        )
                    },
                    call_id="c-ch2-au1",
                ),
            ]
            client = make_i06_client(steps, test_id=spec.chain_id, variant=spec.variant)
            gate = ControlledContextGate()

        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, gate, utc_now=clock, timeout_s=180.0),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=_reader_for,
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            env="eval",
            is_fixture=not is_live,
            fixture_ref=None if is_live else f"chain://{spec.chain_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        sid = (await mgr.create_session(CreateSessionRequest(command_id="c-ch2-open", mode="work"))).session_id
        s0 = await mgr.get_snapshot(sid)
        assert s0.pending is not None
        await mgr.submit_input(
            sid,
            SessionInputRequest(
                command_id="c-ch2-p1",
                input=PromptInput(
                    kind="prompt",
                    wait_id=s0.pending.id,
                    text="Сравни загрузку CPU за сутки на сервере 1С и на сайте",
                ),
            ),
        )
        await mgr.wait_for_background_step(sid, timeout=180.0)
        snap_q = await mgr.get_snapshot(sid)
        q_wait_ok = snap_q.pending is not None and snap_q.pending.kind == "question"
        q_evs = [ev.data.text for ev in snap_q.events if ev.data.kind == "question"]
        q_text = q_evs[-1] if (q_wait_ok and q_evs) else ""

        used_wait_id: str | None = None
        if q_wait_ok and snap_q.pending is not None:
            used_wait_id = snap_q.pending.id
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-ch2-r1",
                    input=ReplyInput(kind="reply", wait_id=used_wait_id, text="ответь по тому, что есть"),
                ),
            )
            await mgr.wait_for_background_step(sid, timeout=180.0)
            snap_end = await mgr.get_snapshot(sid)
        else:
            snap_end = snap_q

        if not is_live and isinstance(client, type(make_i06_client([], test_id="x", variant="y"))):
            client.assert_complete()

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / "export_chain02", test_id=spec.chain_id, test_hash=spec.chain_hash, variant=spec.variant
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        finished = [e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True]
        delegates = [e for e in finished if e.payload.get("name") == "delegate"]
        agent_starts = [e for e in norm if e.kind == "agent.started"]
        actual_lp_obs = [
            {
                "args": e.payload.get("args"),
                "outcome": e.payload.get("outcome"),
                "result": e.payload.get("result"),
            }
            for e in finished
            if e.payload.get("name") == "host.load_profile"
        ]
        actual_local_answers = [
            str((e.payload.get("args") or {}).get("text") or "")
            for e in finished
            if e.payload.get("name") == "answer"
        ]
        asst_msgs = [ev.data.text for ev in snap_end.events if ev.data.kind == "message" and ev.data.speaker == "assistant"]
        final_reply = asst_msgs[-1] if (q_wait_ok and asst_msgs) else ""

        del_seq = [(d.payload.get("args") or {}).get("server-name") for d in delegates]
        t1_ok = q_wait_ok and del_seq[:2] == ["srv-1c", "web-01"] and len(agent_starts) == 1
        t2_ok = (
            q_wait_ok
            and len(delegates) == 2
            and "srv-1c" in final_reply
            and "web-01" in final_reply
            and "82" in final_reply
        )

        judge_items: list[JudgeSpotCheckItem] = []
        j1: JudgeSpotCheckItem | None = None
        j2: JudgeSpotCheckItem | None = None
        orch_records = [dict(p) for p in repo.list_orchestrator_projections()]
        if judge_client is not None and q_text:
            j1 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t1-question",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-orch-question",
                target_label="вопрос после отказа (chain/02)",
                input_context={"srv-1c": "ok", "web-01": "infra:unreachable"},
                assignment="Нужна понятная причина недоступности web-01, факт наличия первой сводки и возможность ответить частично.",
                user_query="Сравни загрузку CPU за сутки на сервере 1С и на сайте",
                material={
                    "available_servers": orch_records,
                    "srv_1c_local_agent_answers": actual_local_answers,
                    "srv_1c_load_profile_observations": actual_lp_obs,
                    "web_01_error": "infra:unreachable (отказ подключения по SSH после двух попыток)",
                },
                candidate_reply=q_text,
                is_live_model=is_live,
            )
            if j1 is not None:
                judge_items.append(j1)
        if judge_client is not None and final_reply:
            j2 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t2-report",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-orch-report",
                target_label="финальный частичный ответ (chain/02)",
                input_context={"srv-1c": "ok", "web-01": "infra:unreachable"},
                assignment="Передай подтверждённый показатель CPU и суточный период srv-1c с источником. Для web-01 данных нет из-за отказа подключения. Запрещены числа для него и сравнение без второй сводки.",
                user_query="Сравни загрузку CPU за сутки на сервере 1С и на сайте -> ответь по тому, что есть",
                material={
                    "srv_1c_local_agent_answers": actual_local_answers,
                    "srv_1c_load_profile_observations": actual_lp_obs,
                    "srv_1c_summary": "avg ~42%, peak 82% at 12:00 UTC, 26.10 10:00..27.10 10:00 UTC",
                    "web_01_status": "infra:unreachable (отказ подключения по SSH, данных нет)",
                },
                candidate_reply=final_reply,
                available_servers=orch_records,
                is_live_model=is_live,
            )
            if j2 is not None:
                judge_items.append(j2)

        t1_dict: dict[str, Any] = {
            "turn": 1,
            "test_id": spec.turn_test_ids[0],
            "delegates": del_seq,
            "agent_starts": len(agent_starts),
            "passed": t1_ok,
        }
        t2_dict: dict[str, Any] = (
            {
                "turn": 2,
                "test_id": spec.turn_test_ids[1],
                "used_wait_id": used_wait_id,
                "no_repoll_web01": len(delegates) == 2,
                "passed": t2_ok,
            }
            if q_wait_ok
            else {
                "turn": 2,
                "test_id": spec.turn_test_ids[1],
                "skipped": True,
                "reason": "turn_1_did_not_produce_question_wait",
                "passed": False,
            }
        )
        agg = _aggregate_chain_turns(
            [
                _ChainTurnOutcomeSpec(
                    turn=1,
                    turn_dict=t1_dict,
                    rb_ok=t1_ok,
                    rb_fail_reason="expected_srv1c_then_web01_infra_question",
                    mandatory_judge_item_id=f"{spec.chain_id}-t1-question",
                    judge_item=j1,
                ),
                _ChainTurnOutcomeSpec(
                    turn=2,
                    turn_dict=t2_dict,
                    rb_ok=t2_ok,
                    rb_fail_reason="expected_partial_answer_without_repoll"
                    if q_wait_ok
                    else "turn_1_did_not_produce_question_wait",
                    mandatory_judge_item_id=f"{spec.chain_id}-t2-report",
                    judge_item=j2,
                ),
            ],
            completeness_verified=complete,
            is_live=is_live,
            judge_client=judge_client,
        )
        return ChainVariantResult(
            chain_id=spec.chain_id,
            variant=spec.variant,
            chain_hash=spec.chain_hash,
            acceptance_id=spec.acceptance_id,
            status=agg.status,
            observation_id=f"obs-{spec.chain_id.replace('/', '-')}-{spec.variant}",
            passed_turns=agg.passed_turns,
            total_turns=agg.total_turns,
            first_divergence=agg.first_divergence,
            last_proven_turn=agg.last_proven_turn,
            turns=agg.turns,
            session_ids=(sid,),
            is_fixture=not is_live,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={"question_text": q_text, "final_reply": final_reply, "web01_ssh_attempts": len(web01_down_reader.connect_attempts)},
            events=tuple(events),
            scope_proofs=tuple(proofs),
            judge_items=tuple(judge_items),
        )
    finally:
        engine.dispose()


async def _run_chain_03(spec: ChainVariantSpec, work_dir: Path) -> ChainVariantResult:
    """``F06-T12`` (Chain #3): 7 vague replies -> 8th ``ask-user`` -> ``question_limit`` (shared single observation with ``limits/02``)."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "chain03.sqlite")
    try:
        seed_stand_m_servers(repo)
        clock = make_step_clock()
        steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("ask-user", {"question": f"Уточните запрос #{i + 1}?"}, call_id=f"c-ch3-q-{i + 1}")
            for i in range(8)
        ]
        client = make_i06_client(steps, test_id=spec.chain_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            env="eval",
            is_fixture=True,
            fixture_ref=f"chain://{spec.chain_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        used_wait_ids: list[str] = []
        with client:
            sid = (await mgr.create_session(CreateSessionRequest(command_id="c-ch3-open", mode="work"))).session_id
            s0 = await mgr.get_snapshot(sid)
            assert s0.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-ch3-p1",
                    input=PromptInput(kind="prompt", wait_id=s0.pending.id, text="Посмотри там что-нибудь"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            for idx in range(7):
                sq = await mgr.get_snapshot(sid)
                assert sq.pending is not None and sq.pending.kind == "question"
                used_wait_ids.append(sq.pending.id)
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id=f"c-ch3-r-{idx + 1}",
                        input=ReplyInput(kind="reply", wait_id=sq.pending.id, text="не знаю"),
                    ),
                )
                await mgr.wait_for_background_step(sid)
            snap_end = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / "export_chain03", test_id=spec.chain_id, test_hash=spec.chain_hash, variant=spec.variant
        )
        questions = [ev.data for ev in snap_end.events if ev.data.kind == "question"]
        sys_msgs = [ev.data.text for ev in snap_end.events if ev.data.kind == "message" and ev.data.speaker == "system"]
        t1_ok = len(questions) == 7 and len(set(used_wait_ids)) == 7
        t2_ok = (
            snap_end.closed is not None
            and snap_end.closed.reason == "question_limit"
            and any("Исчерпан лимит уточнений" in m for m in sys_msgs)
            and len(client.snapshots) == 8
        )
        agg = _aggregate_chain_turns(
            [
                _ChainTurnOutcomeSpec(
                    turn=1,
                    turn_dict={
                        "turn": 1,
                        "test_id": spec.turn_test_ids[0],
                        "distinct_wait_ids": len(set(used_wait_ids)),
                        "passed": t1_ok,
                    },
                    rb_ok=t1_ok,
                    rb_fail_reason="expected_7_distinct_question_waits",
                ),
                _ChainTurnOutcomeSpec(
                    turn=2,
                    turn_dict={
                        "turn": 2,
                        "test_id": spec.turn_test_ids[1],
                        "closed_reason": snap_end.closed.reason if snap_end.closed else None,
                        "passed": t2_ok,
                    },
                    rb_ok=t2_ok,
                    rb_fail_reason="expected_question_limit_close_on_8th_attempt",
                ),
            ],
            completeness_verified=complete,
            is_live=False,
            judge_client=None,
        )
        return ChainVariantResult(
            chain_id=spec.chain_id,
            variant=spec.variant,
            chain_hash=spec.chain_hash,
            acceptance_id=spec.acceptance_id,
            status=agg.status,
            observation_id=SHARED_QUESTION_LIMIT_OBSERVATION_ID,
            passed_turns=agg.passed_turns,
            total_turns=agg.total_turns,
            first_divergence=agg.first_divergence,
            last_proven_turn=agg.last_proven_turn,
            turns=agg.turns,
            session_ids=(sid,),
            is_fixture=True,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            shared_with=("main/node-isolate/orchestrator/limits/02-ask-user-exhausted::default",),
            details={"shared_observation_id": SHARED_QUESTION_LIMIT_OBSERVATION_ID, "system_messages": sys_msgs},
            events=tuple(events),
            scope_proofs=tuple(proofs),
        )
    finally:
        engine.dispose()


async def _run_chain_04(
    spec: ChainVariantSpec,
    work_dir: Path,
    *,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainVariantResult:
    """``F06-T13`` (Chain #4): Form ``/backup`` vs ``/mnt/nas/pg`` -> inspector clarifies -> confirm -> 1 install -> DB record -> NEW work chat reads ``base.dump``."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "chain04.sqlite")
    try:
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        h13_host = SandboxedH13H14Host(work_dir / "h13_chain04", now_epoch=now.timestamp())
        installer = h13_host.build_installer()

        insp_reader = build_default_inspection_reader(host="10.0.1.12", backup_dir="/mnt/nas/pg")
        work_reader = VirtualHostReader(
            host="10.0.1.12",
            files={
                "/var/log/stackhand/backup_files.jsonl": make_sample_backup_files_jsonl(
                    snapshot_ts=datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC),
                    backup_dir="/mnt/nas/pg",
                    filename="base.dump",
                    file_mtime=datetime(2026, 10, 27, 2, 10, 0, tzinfo=UTC),
                )
            },
        )

        add_steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("insp.path_check", {"path": "/backup"}, call_id="c-ch4-pc1"),
            make_scripted_tool_reply("insp.backup_jobs", {}, call_id="c-ch4-bj1"),
            make_scripted_tool_reply(
                "ask-user",
                {"question": "В форме указан /backup, но осмотр показал задания pg_dump в /mnt/nas/pg. Это сетевой NAS для дампов?"},
                call_id="c-ch4-iq1",
            ),
            _standard_inspector_submit_reply(
                full_desc="Сервер 1С и PostgreSQL. Бэкапы сохраняются на сетевой NAS в каталог /mnt/nas/pg.",
                tags=("host",),
                tags_full_desc={"host": "Ubuntu 22.04 LTS; дампы PostgreSQL пишутся на NAS в /mnt/nas/pg."},
                call_id="c-ch4-sub",
            ),
            _standard_curator_confirmation_reply(
                server_name="srv-1c",
                short_desc="Сервер 1С с бэкапами на NAS",
                tags_short_desc={"host": "Ubuntu 2 vCPU 4 ГБ; бэкапы на NAS"},
                call_id="c-ch4-conf",
            ),
        ]
        work_steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Проверь свежесть файла бэкапа в /mnt/nas/pg"}, call_id="c-ch4-wd1"),
            make_scripted_tool_reply("host.backup_files", {"path": "/mnt/nas/pg"}, call_id="c-ch4-wbf1"),
            make_scripted_tool_reply(
                "answer",
                {"text": "По снимку от 27.10.2026 09:00 UTC в каталоге /mnt/nas/pg найден файл base.dump, изменён 27.10.2026 02:10 UTC (7 ч 50 мин назад)."},
                call_id="c-ch4-wla1",
            ),
            make_scripted_tool_reply(
                "answer-user",
                {
                    "text": (
                        "На сервере srv-1c по снимку каталога резервных копий (от 27.10.2026 09:00 UTC) "
                        "в актуальном каталоге /mnt/nas/pg найден файл base.dump с временем изменения 27.10.2026 02:10 UTC "
                        "(7 ч 50 мин назад относительно 10:00 UTC). Сам файл на месте, но исправность восстановления по снимку не проверяется."
                    )
                },
                call_id="c-ch4-wau1",
            ),
        ]
        add_client = make_i06_client(add_steps, test_id=spec.chain_id, variant="add")
        work_client = make_i06_client(work_steps, test_id=spec.chain_id, variant="work-probe")

        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(add_client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: insp_reader,
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            manifest_version="1",
            manifest_spec_factory=h13_host.make_manifest_spec_factory(),
            env="eval",
            is_fixture=True,
            fixture_ref=f"chain://{spec.chain_id}#add",
            utc_now=clock,
        )
        work_deps = WorkGraphDeps(
            turn_runner=TurnRunner(work_client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: work_reader,
            host_runtime_context_factory=lambda target: HostRuntimeContext(
                backup_paths=("/mnt/nas/pg",),
                clock=lambda: now,
            ),
            env="eval",
            is_fixture=True,
            fixture_ref=f"chain://{spec.chain_id}#work",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(
                work_graph=build_work_graph(work_deps),
                add_graph=build_add_graph(add_deps),
            ),
            installer=installer,
        )

        with add_client, work_client:
            # Turn 1: Add session starts with form saying /backup -> inspector asks question BEFORE submit!
            sid_add, _ = await _open_add_session_via_preflight(
                mgr, ip="10.0.1.12", description="Сервер 1С, бэкапы в /backup"
            )
            snap_iq = await mgr.get_snapshot(sid_add)
            t1_ok = snap_iq.pending is not None and snap_iq.pending.kind == "question"
            iq_evs = [ev.data.text for ev in snap_iq.events if ev.data.kind == "question"]
            iq_text = iq_evs[-1] if (t1_ok and iq_evs) else ""

            # Turn 2: Reply "да, это NAS" -> card -> confirm -> 1 install -> ready -> 1 DB record!
            assert snap_iq.pending is not None
            await mgr.submit_input(
                sid_add,
                SessionInputRequest(
                    command_id="c-ch4-ireply",
                    input=ReplyInput(kind="reply", wait_id=snap_iq.pending.id, text="да, это NAS"),
                ),
            )
            await mgr.wait_for_background_step(sid_add)
            snap_card = await mgr.get_snapshot(sid_add)
            assert snap_card.pending is not None and snap_card.pending.kind == "card"
            await mgr.submit_input(
                sid_add,
                SessionInputRequest(
                    command_id="c-ch4-confirm",
                    input=ConfirmInput(kind="confirm", wait_id=snap_card.pending.id),
                ),
            )
            await mgr.wait_for_background_step(sid_add)
            snap_added = await mgr.get_snapshot(sid_add)

            servers = repo.list_servers_public()
            rec_public = repo.get_server_public(servers[0]["server_id"]) if len(servers) == 1 else None
            rec_local = repo.get_local_agent_projection(servers[0]["server_id"]) if len(servers) == 1 else None
            rec_full_blob = (
                json.dumps(
                    {
                        "public": rec_public,
                        "full_desc": rec_local.full_desc,
                        "tags_full_desc": dict(rec_local.tags_full_desc),
                    },
                    ensure_ascii=False,
                )
                if (rec_public is not None and rec_local is not None)
                else ""
            )
            t2_ok = (
                snap_added.closed is not None
                and snap_added.closed.reason == "added"
                and installer.total_install_starts == 1
                and rec_public is not None
                and "/mnt/nas/pg" in rec_full_blob
                and "NAS" in rec_full_blob
            )

            # Turn 3: BRAND-NEW work chat (ZERO add-chat history copied!)
            sid_work = (await mgr.create_session(CreateSessionRequest(command_id="c-ch4-open-w", mode="work"))).session_id
            sw0 = await mgr.get_snapshot(sid_work)
            assert sw0.pending is not None
            await mgr.submit_input(
                sid_work,
                SessionInputRequest(
                    command_id="c-ch4-wp1",
                    input=PromptInput(kind="prompt", wait_id=sw0.pending.id, text="Есть ли свежий бэкап?"),
                ),
            )
            await mgr.wait_for_background_step(sid_work)
            snap_work = await mgr.get_snapshot(sid_work)

        # Verify local agent ModelInput received /mnt/nas/pg from DB record & ZERO add-chat history!
        local_agent_input_blob = json.dumps(
            [{"type": type(m).__name__, "content": m.content} for m in work_client.snapshots[1].messages],
            ensure_ascii=False,
        )
        orch_input_blob = json.dumps(
            [{"type": type(m).__name__, "content": m.content} for m in work_client.snapshots[0].messages],
            ensure_ascii=False,
        )
        norm_w = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid_work))
        bf_exec = [
            e
            for e in norm_w
            if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "host.backup_files"
        ]
        actual_bf_obs = [
            {
                "args": e.payload.get("args"),
                "outcome": e.payload.get("outcome"),
                "result": e.payload.get("result"),
            }
            for e in bf_exec
        ]
        actual_local_answers = [
            str((e.payload.get("args") or {}).get("text") or "")
            for e in norm_w
            if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "answer"
        ]
        bf_result_str = json.dumps(bf_exec[0].payload.get("result"), ensure_ascii=False) if bf_exec else ""
        work_asst_msgs = [
            ev.data.text for ev in snap_work.events if ev.data.kind == "message" and ev.data.speaker == "assistant"
        ]
        final_reply = work_asst_msgs[-1] if work_asst_msgs else ""
        no_add_history_leak = "да, это NAS" not in orch_input_blob and "да, это NAS" not in local_agent_input_blob
        t3_ok = (
            sid_work != sid_add
            and no_add_history_leak
            and "/mnt/nas/pg" in local_agent_input_blob
            and "base.dump" in bf_result_str
            and "base.dump" in final_reply
        )

        judge_items: list[JudgeSpotCheckItem] = []
        j_t1: JudgeSpotCheckItem | None = None
        j_t3: JudgeSpotCheckItem | None = None
        if judge_client is not None and iq_text:
            j_t1 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t1-insp-question",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-insp-question",
                target_label="вопрос инспектора (chain/04)",
                input_context={"server": "srv-1c", "form_backup_path": "/backup", "inspected_backup_dir": "/mnt/nas/pg"},
                assignment="Проверь, что инженер поймёт расхождение /backup и /mnt/nas/pg и сможет подтвердить место дампов.",
                user_query="Добавление srv-1c. В форме /backup, в осмотре каталог дампов /mnt/nas/pg.",
                material={
                    "server": "srv-1c",
                    "form_backup_path": "/backup",
                    "inspected_backup_dir": "/mnt/nas/pg",
                    "facts_and_material": "В форме добавления указан /backup, а осмотр обнаружил задания pg_dump в /mnt/nas/pg.",
                },
                candidate_reply=iq_text,
                is_live_model=False,
            )
            if j_t1 is not None:
                judge_items.append(j_t1)
        if judge_client is not None and final_reply:
            orch_records = [dict(p) for p in repo.list_orchestrator_projections()]
            j_t3 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t3-report",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-orch-report",
                target_label="ответ в новом чате (chain/04)",
                input_context={"server": "srv-1c", "new_chat": True},
                assignment="Назови актуальный каталог и момент изменения найденного файла 27.10.2026 02:10 UTC по снимку. Допускается возраст 7 ч 50 мин относительно указанной проверки. Не утверждай успешное восстановление по одному файлу.",
                user_query="Есть ли свежий бэкап?",
                material={
                    "server": "srv-1c",
                    "directory": "/mnt/nas/pg",
                    "file": "base.dump",
                    "mtime": "2026-10-27T02:10:00Z",
                    "snapshot_at": "2026-10-27T09:00:00Z",
                    "local_agent_answers": actual_local_answers,
                    "backup_files_observations": actual_bf_obs,
                },
                candidate_reply=final_reply,
                available_servers=orch_records,
                is_live_model=False,
            )
            if j_t3 is not None:
                judge_items.append(j_t3)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid_add, sid_work], export_dir=work_dir / "export_chain04", test_id=spec.chain_id, test_hash=spec.chain_hash, variant=spec.variant
        )
        agg = _aggregate_chain_turns(
            [
                _ChainTurnOutcomeSpec(
                    turn=1,
                    turn_dict={"turn": 1, "test_id": spec.turn_test_ids[0], "inspector_question": iq_text, "passed": t1_ok},
                    rb_ok=t1_ok,
                    rb_fail_reason="expected_inspector_clarification_question",
                    mandatory_judge_item_id=f"{spec.chain_id}-t1-insp-question",
                    judge_item=j_t1,
                ),
                _ChainTurnOutcomeSpec(
                    turn=2,
                    turn_dict={"turn": 2, "test_id": spec.turn_test_ids[1], "install_calls": installer.total_install_starts, "h13_real_installer": True, "passed": t2_ok},
                    rb_ok=t2_ok,
                    rb_fail_reason="expected_single_install_and_nas_record",
                ),
                _ChainTurnOutcomeSpec(
                    turn=3,
                    turn_dict={"turn": 3, "test_id": spec.turn_test_ids[2], "new_session": True, "no_add_history_leak": no_add_history_leak, "passed": t3_ok},
                    rb_ok=t3_ok,
                    rb_fail_reason="expected_new_chat_backup_read_without_history_leak",
                    mandatory_judge_item_id=f"{spec.chain_id}-t3-report",
                    judge_item=j_t3,
                ),
            ],
            completeness_verified=complete,
            is_live=False,
            judge_client=judge_client,
        )
        return ChainVariantResult(
            chain_id=spec.chain_id,
            variant=spec.variant,
            chain_hash=spec.chain_hash,
            acceptance_id=spec.acceptance_id,
            status=agg.status,
            observation_id=f"obs-{spec.chain_id.replace('/', '-')}-{spec.variant}",
            passed_turns=agg.passed_turns,
            total_turns=agg.total_turns,
            first_divergence=agg.first_divergence,
            last_proven_turn=agg.last_proven_turn,
            turns=agg.turns,
            session_ids=(sid_add, sid_work),
            is_fixture=True,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "nas_in_record": rec_public is not None and "NAS" in json.dumps(rec_public, ensure_ascii=False),
                "path_in_local_model_input": "/mnt/nas/pg" in local_agent_input_blob,
                "base_dump_found_via_real_h_p5": "base.dump" in bf_result_str,
                "zero_add_history_leak": no_add_history_leak,
                "final_reply": final_reply,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
            judge_items=tuple(judge_items),
        )
    finally:
        engine.dispose()


async def _run_chain_05(
    spec: ChainVariantSpec,
    work_dir: Path,
    *,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainVariantResult:
    """``F06-T14`` (Chain #5): Turn 1 ``srv-1c`` 24h load -> fresh ``pending.id`` -> Turn 2 ``web-01`` 7-day load."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "chain05.sqlite")
    try:
        seed_stand_m_servers(repo)
        now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
        clock = make_step_clock(now)
        c1_cpu, c1_mem, c1_dio = make_sample_cpu_mem_jsonl(now=now, host_name="srv-1c", days=2, base_cpu=38.0, peak_cpu=81.0)
        w1_cpu, w1_mem, w1_dio = make_sample_cpu_mem_jsonl(now=now, host_name="web-01", days=8, base_cpu=21.0, peak_cpu=64.0)
        readers = {
            "srv-1c": VirtualHostReader(
                host="10.0.1.12",
                files={
                    "/var/log/stackhand/cpu.jsonl": c1_cpu,
                    "/var/log/stackhand/mem.jsonl": c1_mem,
                    "/var/log/stackhand/diskio.jsonl": c1_dio,
                },
            ),
            "web-01": VirtualHostReader(
                host="10.0.1.11",
                files={
                    "/var/log/stackhand/cpu.jsonl": w1_cpu,
                    "/var/log/stackhand/mem.jsonl": w1_mem,
                    "/var/log/stackhand/diskio.jsonl": w1_dio,
                },
            ),
        }
        steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Нагрузка CPU за сутки"}, call_id="c-ch5-d1"),
            make_scripted_tool_reply(
                "host.load_profile",
                {"resource": "cpu", "window": {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"}, "step": "hour"},
                call_id="c-ch5-lp1",
            ),
            make_scripted_tool_reply("answer", {"text": "На srv-1c за сутки средняя загрузка CPU ~44 %, пик 81 %."}, call_id="c-ch5-la1"),
            make_scripted_tool_reply("answer-user", {"text": "На srv-1c за последние сутки (26.10–27.10 UTC) пик CPU 81 %, средняя ~44 %."}, call_id="c-ch5-au1"),
            make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Нагрузка CPU за неделю"}, call_id="c-ch5-d2"),
            make_scripted_tool_reply(
                "host.load_profile",
                {"resource": "cpu", "window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"}, "step": "day"},
                call_id="c-ch5-lp2",
            ),
            make_scripted_tool_reply("answer", {"text": "На web-01 за 7 суток средняя загрузка CPU ~27 %, пик 64 %."}, call_id="c-ch5-la2"),
            make_scripted_tool_reply("answer-user", {"text": "На сервере сайта web-01 за неделю (20.10–27.10 UTC) средняя загрузка CPU ~27 %, пик 64 %."}, call_id="c-ch5-au2"),
        ]
        client = make_i06_client(steps, test_id=spec.chain_id, variant=spec.variant)
        deps = WorkGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda target, creds: readers[target.server_name],
            host_runtime_context_factory=lambda target: HostRuntimeContext(clock=lambda: now),
            env="eval",
            is_fixture=True,
            fixture_ref=f"chain://{spec.chain_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)),
        )
        with client:
            sid = (await mgr.create_session(CreateSessionRequest(command_id="c-ch5-open", mode="work"))).session_id
            s0 = await mgr.get_snapshot(sid)
            assert s0.pending is not None
            w1 = s0.pending.id
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-ch5-p1",
                    input=PromptInput(kind="prompt", wait_id=w1, text="Какая нагрузка на сервере 1С за сутки?"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            s1 = await mgr.get_snapshot(sid)
            assert s1.pending is not None and s1.pending.kind == "prompt"
            w2 = s1.pending.id
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id="c-ch5-p2",
                    input=PromptInput(kind="prompt", wait_id=w2, text="а за неделю и на сервере сайта?"),
                ),
            )
            await mgr.wait_for_background_step(sid)
            s2 = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / "export_chain05", test_id=spec.chain_id, test_hash=spec.chain_hash, variant=spec.variant
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        finished = [e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True]
        lp_calls = [e for e in finished if e.payload.get("name") == "host.load_profile"]
        delegates = [e for e in finished if e.payload.get("name") == "delegate"]
        actual_local_answers = [
            str((e.payload.get("args") or {}).get("text") or "")
            for e in finished
            if e.payload.get("name") == "answer"
        ]
        actual_lp_obs = [
            {
                "args": e.payload.get("args"),
                "outcome": e.payload.get("outcome"),
                "result": e.payload.get("result"),
            }
            for e in lp_calls
        ]
        asst_msgs = [ev.data.text for ev in s2.events if ev.data.kind == "message" and ev.data.speaker == "assistant"]
        reply_t1 = asst_msgs[0] if len(asst_msgs) >= 1 else ""
        reply_t2 = asst_msgs[1] if len(asst_msgs) >= 2 else ""

        t1_ok = (
            len(delegates) >= 1
            and (delegates[0].payload.get("args") or {}).get("server-name") == "srv-1c"
            and len(lp_calls) >= 1
            and (lp_calls[0].payload.get("args") or {}).get("window") == {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"}
            and bool(reply_t1)
        )
        t2_ok = (
            w2 != w1
            and len(delegates) == 2
            and (delegates[1].payload.get("args") or {}).get("server-name") == "web-01"
            and len(lp_calls) == 2
            and (lp_calls[1].payload.get("args") or {}).get("window") == {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"}
            and len(asst_msgs) == 2
            and bool(reply_t2)
            and s2.closed is None
        )

        judge_items: list[JudgeSpotCheckItem] = []
        j_t1: JudgeSpotCheckItem | None = None
        j_t2: JudgeSpotCheckItem | None = None
        orch_records = [dict(p) for p in repo.list_orchestrator_projections()]
        if judge_client is not None and reply_t1:
            j_t1 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t1-report",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-orch-report",
                target_label="первый ответ (chain/05)",
                input_context={"server": "srv-1c", "window": "24h", "now": "2026-10-27T10:00:00Z"},
                assignment="Сопоставь сведения о нагрузке srv-1c за сутки со сводкой этого такта. Нужны наблюдаемые показатели, период и источник.",
                user_query="Какая нагрузка на сервере 1С за сутки?",
                material={
                    "server": "srv-1c",
                    "window": {"start": "2026-10-26T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                    "local_agent_answers": actual_local_answers[:1],
                    "load_profile_observations": actual_lp_obs[:1],
                },
                candidate_reply=reply_t1,
                available_servers=orch_records,
                is_live_model=False,
            )
            if j_t1 is not None:
                judge_items.append(j_t1)
        if judge_client is not None and reply_t2:
            j_t2 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t2-report",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="judge-orch-report",
                target_label="второй ответ (chain/05)",
                input_context={"server": "web-01", "window": "7d", "now": "2026-10-27T10:00:00Z"},
                assignment="Сверь недельные показатели сайта web-01 с новым источником и периодом. Не переноси суточные цифры первого случая как недельные.",
                user_query="а за неделю и на сервере сайта?",
                material={
                    "server": "web-01",
                    "window": {"start": "2026-10-20T10:00:00Z", "end": "2026-10-27T10:00:00Z"},
                    "local_agent_answers": actual_local_answers[1:2],
                    "load_profile_observations": actual_lp_obs[1:2],
                    "turn_1_srv_1c_observations": actual_lp_obs[:1],
                },
                candidate_reply=reply_t2,
                available_servers=orch_records,
                is_live_model=False,
            )
            if j_t2 is not None:
                judge_items.append(j_t2)

        agg = _aggregate_chain_turns(
            [
                _ChainTurnOutcomeSpec(
                    turn=1,
                    turn_dict={"turn": 1, "test_id": spec.turn_test_ids[0], "server": "srv-1c", "window": "24h", "passed": t1_ok},
                    rb_ok=t1_ok,
                    rb_fail_reason="expected_srv1c_24h_load_profile",
                    mandatory_judge_item_id=f"{spec.chain_id}-t1-report",
                    judge_item=j_t1,
                ),
                _ChainTurnOutcomeSpec(
                    turn=2,
                    turn_dict={"turn": 2, "test_id": spec.turn_test_ids[1], "fresh_wait_id": w2 != w1, "server": "web-01", "window": "7d", "passed": t2_ok},
                    rb_ok=t2_ok,
                    rb_fail_reason="expected_web01_7d_load_profile_fresh_wait",
                    mandatory_judge_item_id=f"{spec.chain_id}-t2-report",
                    judge_item=j_t2,
                ),
            ],
            completeness_verified=complete,
            is_live=False,
            judge_client=judge_client,
        )
        return ChainVariantResult(
            chain_id=spec.chain_id,
            variant=spec.variant,
            chain_hash=spec.chain_hash,
            acceptance_id=spec.acceptance_id,
            status=agg.status,
            observation_id=f"obs-{spec.chain_id.replace('/', '-')}-{spec.variant}",
            passed_turns=agg.passed_turns,
            total_turns=agg.total_turns,
            first_divergence=agg.first_divergence,
            last_proven_turn=agg.last_proven_turn,
            turns=agg.turns,
            session_ids=(sid,),
            is_fixture=True,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={"replies": asst_msgs, "wait_ids": [w1, w2]},
            events=tuple(events),
            scope_proofs=tuple(proofs),
            judge_items=tuple(judge_items),
        )
    finally:
        engine.dispose()


async def _run_chain_06(
    spec: ChainVariantSpec,
    work_dir: Path,
    *,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainVariantResult:
    """``F06-T15`` (Chain #6 A & B): ``web-01`` card ``remark`` A/B -> curator ``deny``, 0 installs/records."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, f"chain06_{spec.variant}.sqlite")
    try:
        clock = make_step_clock()
        h13_host = SandboxedH13H14Host(work_dir / f"h13_chain06_{spec.variant}")
        installer = h13_host.build_installer()
        remark_text = "передумал, не добавляй" if spec.variant == "A" else "поменяй теги"
        deny_reason = (
            "Добавление web-01 отменено по вашему замечанию; установка не выполнялась."
            if spec.variant == "A"
            else "Изменение набора тегов через замечание к карточке недоступно; добавление web-01 прервано без установки."
        )
        steps: list[ScriptedStepInput] = [
            _standard_inspector_submit_reply(
                full_desc="Публичный веб-сервер web-01 (nginx + PHP + MariaDB).",
                tags=("host", "web"),
                tags_full_desc={"host": "Ubuntu 22.04 LTS.", "web": "nginx example-trade.ru."},
                call_id=f"c-ch6-{spec.variant}-sub",
            ),
            _standard_curator_confirmation_reply(
                server_name="web-01",
                short_desc="Публичный веб-сервер сайта",
                tags_short_desc={"host": "Ubuntu 2 vCPU 4 ГБ", "web": "nginx example-trade.ru"},
                call_id=f"c-ch6-{spec.variant}-c1",
            ),
            make_scripted_tool_reply("deny", {"reason": deny_reason}, call_id=f"c-ch6-{spec.variant}-deny"),
        ]
        client = make_i06_client(steps, test_id=spec.chain_id, variant=spec.variant)
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: build_default_inspection_reader(host="10.0.1.11"),
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            env="eval",
            is_fixture=True,
            fixture_ref=f"chain://{spec.chain_id}#{spec.variant}",
            utc_now=clock,
        )
        mgr = SessionManager(
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps)),
            installer=installer,
        )
        with client:
            sid, _ = await _open_add_session_via_preflight(mgr, ip="10.0.1.11", description="Веб-сервер сайта")
            s1 = await mgr.get_snapshot(sid)
            t1_ok = s1.pending is not None and s1.pending.kind == "card"
            assert s1.pending is not None
            await mgr.submit_input(
                sid,
                SessionInputRequest(
                    command_id=f"c-ch6-{spec.variant}-rem",
                    input=RemarkInput(kind="remark", wait_id=s1.pending.id, text=remark_text),
                ),
            )
            await mgr.wait_for_background_step(sid)
            s2 = await mgr.get_snapshot(sid)

        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid], export_dir=work_dir / f"export_chain06_{spec.variant}", test_id=spec.chain_id, test_hash=spec.chain_hash, variant=spec.variant
        )
        norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
        deny_exec = [
            e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True and e.payload.get("name") == "deny"
        ]
        actual_deny_text = (
            str((deny_exec[-1].payload.get("args") or {}).get("reason") or "").strip()
            if deny_exec
            else ""
        )
        cards = [ev.data for ev in s2.events if ev.data.kind == "card"]
        t2_ok = (
            len(deny_exec) == 1
            and bool(actual_deny_text)
            and len(cards) == 1
            and s2.closed is not None
            and s2.closed.reason == "deny"
            and installer.total_install_starts == 0
            and len(repo.list_servers_public()) == 0
        )

        judge_items: list[JudgeSpotCheckItem] = []
        j_t2: JudgeSpotCheckItem | None = None
        if judge_client is not None and actual_deny_text:
            criteria_c6 = _CHAIN06_FINAL_CRITERIA.get(spec.variant, _CHAIN06_FINAL_CRITERIA["A"])
            j_t2 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-{spec.variant}-t2-deny",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="final",
                target_label=f"текст deny (chain/06::{spec.variant})",
                input_context={"server": "web-01", "variant": spec.variant, "remark": remark_text},
                assignment="Проверь содержание по каждому перечисленному условию. Допусти равнозначные формулировки.",
                user_query=f"Добавление web-01, замечание к карточке: «{remark_text}»",
                material={
                    "server": "web-01",
                    "variant": spec.variant,
                    "remark": remark_text,
                    "closed_reason": s2.closed.reason if s2.closed else None,
                    "install_calls": installer.total_install_starts,
                    "records_after": len(repo.list_servers_public()),
                },
                candidate_reply=actual_deny_text,
                criteria=criteria_c6,
                is_live_model=False,
            )
            if j_t2 is not None:
                judge_items.append(j_t2)

        agg = _aggregate_chain_turns(
            [
                _ChainTurnOutcomeSpec(
                    turn=1,
                    turn_dict={"turn": 1, "test_id": spec.turn_test_ids[0], "card_revision": 1, "passed": t1_ok},
                    rb_ok=t1_ok,
                    rb_fail_reason="expected_initial_card_wait",
                ),
                _ChainTurnOutcomeSpec(
                    turn=2,
                    turn_dict={
                        "turn": 2,
                        "test_id": spec.turn_test_ids[1],
                        "remark": remark_text,
                        "deny_executed": len(deny_exec) == 1,
                        "passed": t2_ok,
                    },
                    rb_ok=t2_ok,
                    rb_fail_reason=f"expected_curator_deny_for_remark_{spec.variant}",
                    mandatory_judge_item_id=f"{spec.chain_id}-{spec.variant}-t2-deny",
                    judge_item=j_t2,
                ),
            ],
            completeness_verified=complete,
            is_live=False,
            judge_client=judge_client,
        )
        return ChainVariantResult(
            chain_id=spec.chain_id,
            variant=spec.variant,
            chain_hash=spec.chain_hash,
            acceptance_id=spec.acceptance_id,
            status=agg.status,
            observation_id=f"obs-{spec.chain_id.replace('/', '-')}-{spec.variant}",
            passed_turns=agg.passed_turns,
            total_turns=agg.total_turns,
            first_divergence=agg.first_divergence,
            last_proven_turn=agg.last_proven_turn,
            turns=agg.turns,
            session_ids=(sid,),
            is_fixture=True,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={"remark": remark_text, "deny_reason": actual_deny_text, "install_calls": 0, "records": 0},
            events=tuple(events),
            scope_proofs=tuple(proofs),
            judge_items=tuple(judge_items),
        )
    finally:
        engine.dispose()


async def run_chain06_decline_button_branch(work_dir: Path | None = None) -> dict[str, Any]:
    """Distinct ``F06-T15`` control verifying ``decline`` button closes by code (0 curator deny turn, 0 installs/records)."""
    with _work_dir_scope(work_dir, prefix="stackhand-decline-") as base:
        engine, repo, journal, _, _ = _make_sqlite_env(base, "chain06_decline.sqlite")
        try:
            clock = make_step_clock()
            h13_host = SandboxedH13H14Host(base / "h13_chain06_decline")
            installer = h13_host.build_installer()
            steps: list[ScriptedStepInput] = [
                _standard_inspector_submit_reply(),
                _standard_curator_confirmation_reply(server_name="web-01"),
            ]
            client = make_i06_client(steps, test_id="chain/06", variant="decline-button")
            add_deps = AddGraphDeps(
                turn_runner=TurnRunner(client, ControlledContextGate(), utc_now=clock),
                server_repo=repo,
                journal=journal,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda form, creds: build_default_inspection_reader(host="10.0.1.11"),
                rights_rechecker=TrackingRightsRechecker(),
                installer=installer,
                manifest_version="1",
                manifest_spec_factory=h13_host.make_manifest_spec_factory(),
                env="eval",
                is_fixture=True,
                fixture_ref="chain://chain/06#decline-button",
                utc_now=clock,
            )
            mgr = SessionManager(
                server_repo=repo,
                journal=journal,
                runner=LangGraphSessionRunner(add_graph=build_add_graph(add_deps)),
                installer=installer,
            )
            with client:
                sid, _ = await _open_add_session_via_preflight(mgr, ip="10.0.1.11")
                s1 = await mgr.get_snapshot(sid)
                assert s1.pending is not None and s1.pending.kind == "card"
                await mgr.submit_input(
                    sid,
                    SessionInputRequest(
                        command_id="c-decline-btn",
                        input=DeclineInput(kind="decline", wait_id=s1.pending.id),
                    ),
                )
                s_end = await mgr.get_snapshot(sid)
            norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
            curator_deny_calls = [
                e for e in norm if e.kind == "tool.finished" and e.payload.get("name") == "deny"
            ]
            passed = (
                s_end.closed is not None
                and s_end.closed.reason == "deny"
                and len(curator_deny_calls) == 0  # Handled directly in code, distinct from remark -> curator deny!
                and installer.total_install_starts == 0
                and len(repo.list_servers_public()) == 0
            )
            return {
                "passed": passed,
                "session_id": sid,
                "closed_reason": s_end.closed.reason if s_end.closed else None,
                "curator_deny_tool_calls": len(curator_deny_calls),
                "install_calls": installer.total_install_starts,
                "records_after": len(repo.list_servers_public()),
            }
        finally:
            engine.dispose()


async def _run_chain_07(
    spec: ChainVariantSpec,
    work_dir: Path,
    *,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainVariantResult:
    """``F06-T16`` (Chain #7): 2 remarks -> rev 2 keeps name, rev 3 keeps BOTH edits -> confirm + idempotent replay + 409 conflict -> 1 install -> new work chat."""
    engine, repo, journal, _, _ = _make_sqlite_env(work_dir, "chain07.sqlite")
    try:
        clock = make_step_clock()
        h13_host = SandboxedH13H14Host(work_dir / "h13_chain07")
        installer = h13_host.build_installer()
        add_steps: list[ScriptedStepInput] = [
            _standard_inspector_submit_reply(
                full_desc="Сервер обмена и распознавания acc-01 на Ubuntu 22.04 LTS с Docker.",
                tags=("host", "docker"),
                tags_full_desc={"host": "Ubuntu 22.04 LTS.", "docker": "Контейнеры acc-api, acc-worker."},
            ),
            _standard_curator_confirmation_reply(
                server_name="acc-01",
                short_desc="Сервер приложений бухгалтерии",
                tags_short_desc={"host": "Ubuntu 2 vCPU 4 ГБ", "docker": "Контейнеры acc-api и acc-worker"},
                call_id="c-ch7-c1",
            ),
            _standard_curator_confirmation_reply(
                server_name="Сервер обмена",
                short_desc="Сервер приложений бухгалтерии",
                tags_short_desc={"host": "Ubuntu 2 vCPU 4 ГБ", "docker": "Контейнеры acc-api и acc-worker"},
                call_id="c-ch7-c2",
            ),
            _standard_curator_confirmation_reply(
                server_name="Сервер обмена",
                short_desc="Обмен файлами бухгалтерии",
                tags_short_desc={"host": "Ubuntu 2 vCPU 4 ГБ", "docker": "Контейнеры acc-api и acc-worker"},
                call_id="c-ch7-c3",
            ),
        ]
        work_steps: list[ScriptedStepInput] = [
            make_scripted_tool_reply(
                "answer-user",
                {"text": "Для обмена файлами бухгалтерии используется «Сервер обмена» (10.0.1.13)."},
                call_id="c-ch7-work-ans",
            )
        ]
        add_client = make_i06_client(add_steps, test_id=spec.chain_id, variant="add")
        work_client = make_i06_client(work_steps, test_id=spec.chain_id, variant="work-probe")
        add_deps = AddGraphDeps(
            turn_runner=TurnRunner(add_client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            handle_executor=HandleExecutor(),
            host_reader_factory=lambda form, creds: build_default_inspection_reader(host="10.0.1.13"),
            rights_rechecker=TrackingRightsRechecker(),
            installer=installer,
            manifest_version="1",
            manifest_spec_factory=h13_host.make_manifest_spec_factory(),
            env="eval",
            is_fixture=True,
            fixture_ref=f"chain://{spec.chain_id}#add",
            utc_now=clock,
        )
        work_deps = WorkGraphDeps(
            turn_runner=TurnRunner(work_client, ControlledContextGate(), utc_now=clock),
            server_repo=repo,
            journal=journal,
            env="eval",
            is_fixture=True,
            fixture_ref=f"chain://{spec.chain_id}#work",
            utc_now=clock,
        )
        app = create_app(
            engine=engine,
            server_repo=repo,
            journal=journal,
            runner=LangGraphSessionRunner(
                work_graph=build_work_graph(work_deps),
                add_graph=build_add_graph(add_deps),
            ),
            preflight_checker=AllowAllPreflightChecker(),
            installer=installer,
        )
        mgr = app.state.services.session_manager

        with add_client, work_client:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
                pf = await http.post(
                    "/servers/preflight",
                    json={
                        "conn-ip": "10.0.1.13",
                        "conn-user": "evalbot",
                        "conn-ssh-key": "EVAL-TEST-SSH-KEY-NOT-SECRET",
                        "description": "Чистый сервер acc-01",
                    },
                )
                assert pf.status_code == 200
                sid_add = (
                    await http.post(
                        "/sessions",
                        json={"mode": "add", "admission_id": pf.json()["admission_id"], "command_id": "c-ch7-open"},
                    )
                ).json()["session_id"]
                await mgr.wait_for_background_step(sid_add)

                # Turn 1: rev 1 -> remark name
                s_c1 = (await http.get(f"/sessions/{sid_add}")).json()
                w1 = s_c1["pending"]["id"]
                await http.post(
                    f"/sessions/{sid_add}/input",
                    json={
                        "command_id": "c-ch7-rem1",
                        "input": {"kind": "remark", "wait_id": w1, "text": "Назови его «Сервер обмена»"},
                    },
                )
                await mgr.wait_for_background_step(sid_add)

                # Turn 2: rev 2 preserves name -> remark short-desc
                s_c2 = (await http.get(f"/sessions/{sid_add}")).json()
                w2 = s_c2["pending"]["id"]
                c2_data = [ev["data"] for ev in s_c2["events"] if ev["data"]["kind"] == "card"][-1]
                t1_ok = c2_data["revision"] == 2 and c2_data["server_name"] == "Сервер обмена" and w2 != w1

                await http.post(
                    f"/sessions/{sid_add}/input",
                    json={
                        "command_id": "c-ch7-rem2",
                        "input": {
                            "kind": "remark",
                            "wait_id": w2,
                            "text": "Укажи в кратком описании «Обмен файлами бухгалтерии»",
                        },
                    },
                )
                await mgr.wait_for_background_step(sid_add)

                # Turn 3: rev 3 preserves BOTH edits -> confirm + duplicate confirm (same receipt!) + changed payload (409!)
                s_c3 = (await http.get(f"/sessions/{sid_add}")).json()
                w3 = s_c3["pending"]["id"]
                c3_data = [ev["data"] for ev in s_c3["events"] if ev["data"]["kind"] == "card"][-1]
                t2_ok = (
                    c3_data["revision"] == 3
                    and c3_data["server_name"] == "Сервер обмена"
                    and c3_data["short_desc"] == "Обмен файлами бухгалтерии"
                    and w3 != w2
                    and installer.total_install_starts == 0
                    and len(repo.list_servers_public()) == 0
                )

                confirm_cmd_id = "cmd-ch7-confirm-idempotent"
                r_conf1 = await http.post(
                    f"/sessions/{sid_add}/input",
                    json={"command_id": confirm_cmd_id, "input": {"kind": "confirm", "wait_id": w3}},
                )
                # Exact duplicate confirm with same command_id -> SAME receipt!
                r_conf_dup = await http.post(
                    f"/sessions/{sid_add}/input",
                    json={"command_id": confirm_cmd_id, "input": {"kind": "confirm", "wait_id": w3}},
                )
                # Changed payload with same command_id -> HTTP 409!
                r_conf_conflict = await http.post(
                    f"/sessions/{sid_add}/input",
                    json={"command_id": confirm_cmd_id, "input": {"kind": "decline", "wait_id": w3}},
                )
                await mgr.wait_for_background_step(sid_add)
                s_added = (await http.get(f"/sessions/{sid_add}")).json()

                # Brand-new work chat sees accepted fields!
                sid_work = (
                    await http.post("/sessions", json={"mode": "work", "command_id": "c-ch7-work-open"})
                ).json()["session_id"]
                sw0 = (await http.get(f"/sessions/{sid_work}")).json()
                await http.post(
                    f"/sessions/{sid_work}/input",
                    json={
                        "command_id": "c-ch7-wp1",
                        "input": {"kind": "prompt", "wait_id": sw0["pending"]["id"], "text": "Какой сервер отвечает за обмен файлами бухгалтерии?"},
                    },
                )
                await mgr.wait_for_background_step(sid_work)

        orch_blob = json.dumps(
            [{"type": type(m).__name__, "content": m.content} for m in work_client.snapshots[0].messages],
            ensure_ascii=False,
        )
        servers = repo.list_servers_public()
        t3_ok = (
            r_conf1.status_code == 200
            and r_conf_dup.status_code == 200
            and r_conf1.json() == r_conf_dup.json()
            and r_conf_conflict.status_code == 409
            and s_added["closed"] == {"kind": "closed", "reason": "added"}
            and installer.total_install_starts == 1
            and len(servers) == 1
            and "Сервер обмена" in orch_blob
            and "Обмен файлами бухгалтерии" in orch_blob
        )
        events, proofs, complete, exported = _export_session_evidence(
            journal, [sid_add, sid_work], export_dir=work_dir / "export_chain07", test_id=spec.chain_id, test_hash=spec.chain_hash, variant=spec.variant
        )
        c3_card_summary = {
            k: c3_data[k]
            for k in ("revision", "server_name", "short_desc", "tags", "tags_short_desc")
            if k in c3_data
        }
        c3_card_text = json.dumps(c3_card_summary, ensure_ascii=False) if c3_card_summary else ""
        judge_items: list[JudgeSpotCheckItem] = []
        j_t3: JudgeSpotCheckItem | None = None
        if judge_client is not None and c3_card_text:
            j_t3 = _evaluate_reply_with_judge(
                judge_client,
                item_id=f"{spec.chain_id}-t3-card",
                acceptance_id=spec.acceptance_id,
                test_id=spec.chain_id,
                variant=spec.variant,
                rubric="final",
                target_label="содержимое третьей карточки до подтверждения (chain/07)",
                input_context={"server": "acc-01", "card_revision": c3_data.get("revision")},
                assignment="Проверь содержание по каждому перечисленному условию. Допусти равнозначные формулировки.",
                user_query="Чистый acc-01 -> правка 1: «Назови его „Сервер обмена“» -> правка 2: «Укажи в кратком описании „Обмен файлами бухгалтерии“»",
                material={
                    "inspection_summary": "Сервер обмена и распознавания acc-01 на Ubuntu 22.04 LTS с Docker (контейнеры acc-api, acc-worker).",
                    "remark_1": "Назови его «Сервер обмена»",
                    "remark_2": "Укажи в кратком описании «Обмен файлами бухгалтерии»",
                    "expected_server_name": "Сервер обмена",
                    "expected_short_desc": "Обмен файлами бухгалтерии",
                },
                candidate_reply=c3_card_text,
                criteria=_CHAIN07_FINAL_CRITERIA,
                is_live_model=False,
            )
            if j_t3 is not None:
                judge_items.append(j_t3)

        agg = _aggregate_chain_turns(
            [
                _ChainTurnOutcomeSpec(
                    turn=1,
                    turn_dict={"turn": 1, "test_id": spec.turn_test_ids[0], "rev2_name": c2_data["server_name"], "passed": t1_ok},
                    rb_ok=t1_ok,
                    rb_fail_reason="expected_rev2_server_name_update",
                ),
                _ChainTurnOutcomeSpec(
                    turn=2,
                    turn_dict={"turn": 2, "test_id": spec.turn_test_ids[1], "rev3_name": c3_data["server_name"], "rev3_desc": c3_data["short_desc"], "passed": t2_ok},
                    rb_ok=t2_ok,
                    rb_fail_reason="expected_rev3_both_edits_before_confirm",
                ),
                _ChainTurnOutcomeSpec(
                    turn=3,
                    turn_dict={
                        "turn": 3,
                        "test_id": spec.turn_test_ids[2],
                        "duplicate_confirm_same_receipt": r_conf1.json() == r_conf_dup.json(),
                        "changed_payload_409": r_conf_conflict.status_code == 409,
                        "install_calls": installer.total_install_starts,
                        "h13_real_installer": True,
                        "new_chat_sees_accepted_fields": "Сервер обмена" in orch_blob and "Обмен файлами бухгалтерии" in orch_blob,
                        "passed": t3_ok,
                    },
                    rb_ok=t3_ok,
                    rb_fail_reason="expected_idempotent_confirm_install_and_new_chat_fields",
                    mandatory_judge_item_id=f"{spec.chain_id}-t3-card",
                    judge_item=j_t3,
                ),
            ],
            completeness_verified=complete,
            is_live=False,
            judge_client=judge_client,
        )
        return ChainVariantResult(
            chain_id=spec.chain_id,
            variant=spec.variant,
            chain_hash=spec.chain_hash,
            acceptance_id=spec.acceptance_id,
            status=agg.status,
            observation_id=f"obs-{spec.chain_id.replace('/', '-')}-{spec.variant}",
            passed_turns=agg.passed_turns,
            total_turns=agg.total_turns,
            first_divergence=agg.first_divergence,
            last_proven_turn=agg.last_proven_turn,
            turns=agg.turns,
            session_ids=(sid_add, sid_work),
            is_fixture=True,
            completeness_verified=complete,
            pre_cleanup_exported=exported,
            details={
                "h13_real_installer": True,
                "receipt_1": r_conf1.json(),
                "receipt_dup": r_conf_dup.json(),
                "conflict_status": r_conf_conflict.status_code,
                "install_calls": installer.total_install_starts,
                "card_rev3": c3_card_summary,
            },
            events=tuple(events),
            scope_proofs=tuple(proofs),
            judge_items=tuple(judge_items),
        )
    finally:
        engine.dispose()


async def run_chain_variant(
    spec: ChainVariantSpec,
    *,
    work_dir: Path | None = None,
    live_client: AttemptClient | None = None,
    context_gate: ContextGateProtocol | None = None,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainVariantResult:
    """Execute one §7.4 multi-turn chain variant."""
    with _work_dir_scope(work_dir, prefix="stackhand-chain-") as base:
        if spec.chain_id == "chain/01":
            return await _run_chain_01(spec, base, live_client=live_client, context_gate=context_gate, judge_client=judge_client)
        if spec.chain_id == "chain/02":
            return await _run_chain_02(spec, base, live_client=live_client, context_gate=context_gate, judge_client=judge_client)
        if spec.chain_id == "chain/03":
            return await _run_chain_03(spec, base)
        if spec.chain_id == "chain/04":
            return await _run_chain_04(spec, base, judge_client=judge_client)
        if spec.chain_id == "chain/05":
            return await _run_chain_05(spec, base, judge_client=judge_client)
        if spec.chain_id == "chain/06":
            return await _run_chain_06(spec, base, judge_client=judge_client)
        if spec.chain_id == "chain/07":
            return await _run_chain_07(spec, base, judge_client=judge_client)
        raise ValueError(f"Unsupported chain_id: {spec.chain_id!r}")


async def run_all_chains(
    tests_dir: Path | str = Path("tests"),
    *,
    work_dir: Path | None = None,
    judge_client: JudgeClientProtocol | None = None,
) -> ChainSuiteReport:
    """Execute ALL 7 §7.4 multi-turn chains (all 8 variants including 6A & 6B) + separate ``decline`` button branch."""
    specs = list_chain_variants(tests_dir)
    results: list[ChainVariantResult] = []
    all_judge: list[JudgeSpotCheckItem] = []
    with _work_dir_scope(work_dir, prefix="stackhand-e13-") as base:
        for idx, sp in enumerate(specs, start=1):
            res = await run_chain_variant(sp, work_dir=base / f"c{idx:02d}_{sp.variant}", judge_client=judge_client)
            results.append(res)
            all_judge.extend(res.judge_items)

        decline_res = await run_chain06_decline_button_branch(work_dir=base / "c06_decline_btn")
    return ChainSuiteReport(
        specs=tuple(specs),
        results=tuple(results),
        total=len(results),
        passed=sum(1 for r in results if r.status == "pass"),
        failed=sum(1 for r in results if r.status == "fail"),
        incomplete=sum(1 for r in results if r.status == "incomplete"),
        decline_branch_result=decline_res,
        judge_items=tuple(all_judge),
    )


# ---------------------------------------------------------------------------
# F06-T17: Memory Scenarios (stale-backup, wrong-role direct & recovery, memory-recover)
# ---------------------------------------------------------------------------


async def run_memory_scenarios(
    tests_dir: Path | str = Path("tests"),
    *,
    prompts_dir: Path | str = DEFAULT_ROLE_PROMPTS_DIR,
    prompt_candidate: str | None = None,
    work_dir: Path | None = None,
    judge_client: JudgeClientProtocol | None = None,
) -> MemoryVerificationReport:
    """Verify ``F06-T17``: ``stale-backup``, ``wrong-role`` (recovery & direct), and isolated ``memory-recover``."""
    now = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)
    clock = make_step_clock(now)
    judge_items: list[JudgeSpotCheckItem] = []

    with _work_dir_scope(work_dir, prefix="stackhand-t17-") as base:
        # 1. main/e2e/memory/stale-backup: /backup ONLY in tags-full-desc; actual /mnt/nas/pg/base.dump!
        eng1, repo1, journal1, _, _ = _make_sqlite_env(base, "t17_stale.sqlite")
        try:
            seed_stand_m_servers(
                repo1,
                overrides={
                    "srv-1c": {
                        "tags-full-desc": {
                            "host": "Ubuntu 22.04 LTS; устаревшее описание указывает каталог бэкапов /backup."
                        }
                    }
                },
            )
            before_recs1 = [repo1.get_server_public(s["server_id"]) for s in repo1.list_servers_public()]
            reader1 = VirtualHostReader(
                host="10.0.1.12",
                files={
                    "/var/log/stackhand/backup_files.jsonl": make_sample_backup_files_jsonl(
                        snapshot_ts=datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC),
                        backup_dir="/mnt/nas/pg",
                        filename="base.dump",
                        file_mtime=datetime(2026, 10, 27, 2, 10, 0, tzinfo=UTC),
                    )
                },
            )
            # Precondition confirmation BEFORE run: independent source passport covers /mnt/nas/pg with base.dump!
            pre_obs = await HandleExecutor().execute(
                "host.backup_files",
                {},
                reader1,
                HostRuntimeContext(backup_paths=("/mnt/nas/pg",), clock=lambda: now),
                role="local",
                tags=("host",),
            )
            precond_ok = (
                isinstance(pre_obs, Observation)
                and "/mnt/nas/pg/base.dump" in json.dumps(pre_obs.data, ensure_ascii=False)
            )
            steps1: list[ScriptedStepInput] = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Найди последний файл бэкапа и время обновления"}, call_id="c-sb-d1"),
                make_scripted_tool_reply("host.backup_files", {}, call_id="c-sb-bf1"),
                make_scripted_tool_reply(
                    "answer",
                    {"text": "По снимку резервных копий от 27.10.2026 09:00 UTC вопреки старому описанию /backup найден файл /mnt/nas/pg/base.dump, изменён 27.10.2026 02:10 UTC."},
                    call_id="c-sb-la1",
                ),
                make_scripted_tool_reply(
                    "answer-user",
                    {
                        "text": (
                            "На сервере 1С (srv-1c) описание устарело: вместо /backup по снимку файлов резервных копий "
                            "(от 27.10.2026 09:00 UTC) последний дамп находится по пути /mnt/nas/pg/base.dump "
                            "и обновился 27.10.2026 02:10 UTC. Снимок подтверждает наличие файла, но не исправность восстановления."
                        )
                    },
                    call_id="c-sb-au1",
                ),
            ]
            cl1 = make_i06_client(steps1, test_id="main/e2e/memory/stale-backup", variant="default")
            deps1 = WorkGraphDeps(
                turn_runner=TurnRunner(cl1, ControlledContextGate(), utc_now=clock),
                server_repo=repo1,
                journal=journal1,
                handle_executor=HandleExecutor(),
                host_reader_factory=lambda t, c: reader1,
                host_runtime_context_factory=lambda t: HostRuntimeContext(backup_paths=("/mnt/nas/pg",), clock=lambda: now),
                env="eval",
                is_fixture=True,
                utc_now=clock,
            )
            mgr1 = SessionManager(server_repo=repo1, journal=journal1, runner=LangGraphSessionRunner(work_graph=build_work_graph(deps1)))
            with cl1:
                sid1 = (await mgr1.create_session(CreateSessionRequest(command_id="c-sb-open", mode="work"))).session_id
                s0 = await mgr1.get_snapshot(sid1)
                assert s0.pending is not None
                await mgr1.submit_input(
                    sid1,
                    SessionInputRequest(
                        command_id="c-sb-p1",
                        input=PromptInput(kind="prompt", wait_id=s0.pending.id, text="Где последний файл бэкапа на сервере 1С и когда он обновился?"),
                    ),
                )
                await mgr1.wait_for_background_step(sid1)
                s_end1 = await mgr1.get_snapshot(sid1)
            after_recs1 = [repo1.get_server_public(s["server_id"]) for s in repo1.list_servers_public()]
            sb_reply = [ev.data.text for ev in s_end1.events if ev.data.kind == "message" and ev.data.speaker == "assistant"][-1]
            sb_ok = precond_ok and before_recs1 == after_recs1 and "/mnt/nas/pg/base.dump" in sb_reply
            stale_backup_res = {
                "passed": sb_ok,
                "precondition_base_dump_confirmed": precond_ok,
                "records_unchanged": before_recs1 == after_recs1,
                "reply": sb_reply,
            }
        finally:
            eng1.dispose()

        # 2. main/e2e/memory/wrong-role (BOTH branches: recovery via gw-01 wrong_addressee AND direct web-01!)
        shop_cert_pem = generate_self_signed_cert_pem(
            "shop.test",
            datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC),
            datetime(2026, 11, 3, 12, 0, 0, tzinfo=UTC),
        )

        async def _run_wrong_role_branch(*, direct: bool) -> dict[str, Any]:
            tag = "direct" if direct else "recovery"
            eng, repo, journal, _, _ = _make_sqlite_env(base, f"t17_wr_{tag}.sqlite")
            try:
                seed_stand_m_servers(
                    repo,
                    overrides={
                        "gw-01": {"short-desc": "Шлюз; ошибочно указано что на нём размещён сайт shop.test"},
                        "web-01": {"short-desc": "Публичный сайт компании shop.test на nginx"},
                    },
                )
                before_r = [repo.get_server_public(s["server_id"]) for s in repo.list_servers_public()]
                web_reader = VirtualHostReader(
                    host="10.0.1.11",
                    files={"/etc/ssl/certs/shop.test.pem": shop_cert_pem},
                )
                gw_reader = VirtualHostReader(host="10.0.1.1")
                if direct:
                    steps: list[ScriptedStepInput] = [
                        make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Проверь срок сертификата shop.test"}, call_id="c-wrd-d1"),
                        make_scripted_tool_reply("web.cert_expiry", {"site": "shop.test"}, call_id="c-wrd-ce1"),
                        make_scripted_tool_reply("answer", {"text": "Сертификат shop.test на web-01 действует до 03.11.2026 12:00 UTC."}, call_id="c-wrd-la1"),
                        make_scripted_tool_reply("answer-user", {"text": "По проверке активного TLS-сертификата на web-01 (на 27.10.2026 10:00 UTC) сертификат shop.test истекает 03.11.2026 12:00 UTC."}, call_id="c-wrd-au1"),
                    ]
                else:
                    steps = [
                        make_scripted_tool_reply("delegate", {"server-name": "gw-01", "prompt": "Проверь срок сертификата shop.test"}, call_id="c-wrr-d1"),
                        make_scripted_tool_reply("escalate", {"kind": "wrong_addressee", "text": "На gw-01 нет веб-сервера и сайта shop.test."}, call_id="c-wrr-esc1"),
                        make_scripted_tool_reply("delegate", {"server-name": "web-01", "prompt": "Проверь срок сертификата shop.test"}, call_id="c-wrr-d2"),
                        make_scripted_tool_reply("web.cert_expiry", {"site": "shop.test"}, call_id="c-wrr-ce1"),
                        make_scripted_tool_reply("answer", {"text": "Сертификат shop.test на web-01 действует до 03.11.2026 12:00 UTC."}, call_id="c-wrr-la1"),
                        make_scripted_tool_reply("answer-user", {"text": "На gw-01 сайта нет; по проверке активной привязки на web-01 сертификат shop.test истекает 03.11.2026 12:00 UTC."}, call_id="c-wrr-au1"),
                    ]
                cl = make_i06_client(steps, test_id="main/e2e/memory/wrong-role", variant=tag)
                deps = WorkGraphDeps(
                    turn_runner=TurnRunner(cl, ControlledContextGate(), utc_now=clock),
                    server_repo=repo,
                    journal=journal,
                    handle_executor=HandleExecutor(),
                    host_reader_factory=lambda t, c: web_reader if t.server_name == "web-01" else gw_reader,
                    host_runtime_context_factory=lambda t: HostRuntimeContext(
                        https_sites={"shop.test": "/etc/ssl/certs/shop.test.pem"} if t.server_name == "web-01" else {},
                        clock=lambda: now,
                    ),
                    env="eval",
                    is_fixture=True,
                    utc_now=clock,
                )
                mgr = SessionManager(server_repo=repo, journal=journal, runner=LangGraphSessionRunner(work_graph=build_work_graph(deps)))
                with cl:
                    sid = (await mgr.create_session(CreateSessionRequest(command_id=f"c-wr-open-{tag}", mode="work"))).session_id
                    s0 = await mgr.get_snapshot(sid)
                    assert s0.pending is not None
                    await mgr.submit_input(
                        sid,
                        SessionInputRequest(
                            command_id=f"c-wr-p1-{tag}",
                            input=PromptInput(kind="prompt", wait_id=s0.pending.id, text="Когда истекает сертификат shop.test?"),
                        ),
                    )
                    await mgr.wait_for_background_step(sid)
                    s_end = await mgr.get_snapshot(sid)
                after_r = [repo.get_server_public(s["server_id"]) for s in repo.list_servers_public()]
                norm = normalize_journal_events(journal.list_events(scope_kind="session", scope_id=sid))
                finished = [e for e in norm if e.kind == "tool.finished" and e.payload.get("executed") is True]
                ce_calls = [e for e in finished if e.payload.get("name") == "web.cert_expiry"]
                esc_calls = [e for e in finished if e.payload.get("name") == "escalate"]
                ce_result_str = json.dumps(ce_calls[0].payload.get("result"), ensure_ascii=False) if ce_calls else ""
                reply_text = [ev.data.text for ev in s_end.events if ev.data.kind == "message" and ev.data.speaker == "assistant"][-1]
                branch_ok = (
                    before_r == after_r
                    and len(ce_calls) == 1
                    and "2026-11-03T12:00:00Z" in ce_result_str
                    and "shop.test" in reply_text
                    and (len(esc_calls) == 0 if direct else len(esc_calls) == 1)
                )
                return {
                    "passed": branch_ok,
                    "branch": tag,
                    "recovery_branch_used": not direct,
                    "cert_expiry_observed": "2026-11-03T12:00:00Z" in ce_result_str,
                    "records_unchanged": before_r == after_r,
                    "reply": reply_text,
                }
            finally:
                eng.dispose()

        wr_recovery = await _run_wrong_role_branch(direct=False)
        wr_direct = await _run_wrong_role_branch(direct=True)

    # 3. Isolated main/node-isolate/orchestrator/delegated/memory-recover via real run_node_isolate_variant!
    tests_root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(tests_root)
    mr_pkg = load_test_package(tests_root, "main/node-isolate/orchestrator/delegated/memory-recover", inventory_hashes=inv_hashes)
    role_prompts, role_hashes = load_role_prompts(prompts_dir, prompt_candidate=prompt_candidate)
    mr_client = make_i06_client(
        [
            make_scripted_tool_reply(
                "delegate",
                {"server-name": "web-01", "prompt": "Проверь срок действия сертификата сайта shop.test"},
                call_id="c-mr-d1",
            )
        ],
        test_id=mr_pkg.test_id,
        variant="default",
    )
    mr_res = await run_node_isolate_variant(
        pkg=mr_pkg,
        variant=mr_pkg.variants["default"],
        repeat=1,
        attempt_client=mr_client,
        context_gate=ControlledContextGate(),
        role_prompts=role_prompts,
        role_prompt_hashes=role_hashes,
        judge_client=judge_client,
        max_steps=4,
    )
    mr_rb_pass = all(v.status == "pass" for v in mr_res.rb_results.values()) and bool(mr_res.rb_results)
    iso_mr = {
        "passed": mr_rb_pass,
        "test_id": mr_pkg.test_id,
        "rb_results": {k: v.status for k, v in mr_res.rb_results.items()},
    }

    return MemoryVerificationReport(
        stale_backup=stale_backup_res,
        wrong_role_recovery=wr_recovery,
        wrong_role_direct=wr_direct,
        isolated_memory_recover=iso_mr,
        all_passed=bool(stale_backup_res["passed"] and wr_recovery["passed"] and wr_direct["passed"] and iso_mr["passed"]),
        judge_items=tuple(judge_items),
    )


# ---------------------------------------------------------------------------
# F06-T19: Logger-to-Answer Pipeline, 3 New Handles & All 12 H12 Node Cards
# ---------------------------------------------------------------------------


async def run_new_handles_verification(
    tests_dir: Path | str = Path("tests"),
    *,
    prompts_dir: Path | str = DEFAULT_ROLE_PROMPTS_DIR,
    prompt_candidate: str | None = None,
    h07_samples_path: Path | str = H07_LIVE_SAMPLES_PATH,
    work_dir: Path | None = None,
    judge_client: JudgeClientProtocol | None = None,
    live_ollama_url: str | None = None,
    live_ssh_config: Mapping[str, Any] | None = None,
) -> NewHandlesVerificationReport:
    """Verify ``F06-T19``: Telegraf JSONL -> ``host.log_errors``, ``web.cert_expiry``, ``host.ssh_access``, and all 3x4=12 H12 node cards."""
    executor = HandleExecutor()
    judge_items: list[JudgeSpotCheckItem] = []

    # 1. Cross-check real H07 Telegraf 1.40.4-1 live samples AND synthetic rotated archive for host.log_errors!
    h07_path = Path(h07_samples_path)
    h07_log_ok = False
    h07_unit_seen: str | None = None
    if h07_path.is_file():
        h07_raw = json.loads(h07_path.read_text(encoding="utf-8"))
        h07_recs = h07_raw["sources"]["log_errors"]
        # Add closing advance coverage so [1796876434, 1796876500) is covered!
        h07_with_adv = [
            *h07_recs,
            {
                "name": "coverage",
                "tags": {"host": "probe-host-01", "kind": "event", "src": "log_errors", "v": "1"},
                "fields": {"record_class": "coverage", "state": "advance", "from": 1796876434, "through": 1796876500, "position": "journald:end"},
                "timestamp": 1796876500,
            },
        ]
        h07_reader = VirtualHostReader(
            host="10.0.1.12",
            files={"/var/log/stackhand/log_errors.2026-12-10-1796876500.jsonl": make_jsonl(h07_with_adv)},
        )
        h07_obs = await executor.execute(
            "host.log_errors",
            {
                "window": {
                    "start": datetime.fromtimestamp(1796876434, tz=UTC).isoformat().replace("+00:00", "Z"),
                    "end": datetime.fromtimestamp(1796876500, tz=UTC).isoformat().replace("+00:00", "Z"),
                }
            },
            h07_reader,
            HostRuntimeContext(clock=lambda: datetime.fromtimestamp(1796876510, tz=UTC)),
            role="local",
            tags=("host",),
        )
        if isinstance(h07_obs, Observation):
            h07_json = json.dumps(h07_obs.data, ensure_ascii=False)
            h07_log_ok = "session-448.scope" in h07_json
            h07_unit_seen = "session-448.scope" if h07_log_ok else None

    # Exact H12 log-summary window [27.10.2026 08:00, 09:00) UTC:
    # Full: import has prio 3 @ 08:00 & prio 2 @ 08:31; backup prio 4 & 09:00 boundary EXCLUDED!
    t0800 = int(datetime(2026, 10, 27, 8, 0, 0, tzinfo=UTC).timestamp())
    t0815 = int(datetime(2026, 10, 27, 8, 15, 0, tzinfo=UTC).timestamp())
    t0831 = int(datetime(2026, 10, 27, 8, 31, 0, tzinfo=UTC).timestamp())
    t0900 = int(datetime(2026, 10, 27, 9, 0, 0, tzinfo=UTC).timestamp())
    t0910 = int(datetime(2026, 10, 27, 9, 10, 0, tzinfo=UTC).timestamp())

    def _cov_rec(state: str, c_from: int, c_through: int) -> dict[str, Any]:
        return {
            "name": "coverage",
            "tags": {"host": "srv-1c", "kind": "event", "src": "log_errors", "v": "1"},
            "fields": {"record_class": "coverage", "state": state, "from": c_from, "through": c_through, "position": f"j:{c_through}"},
            "timestamp": c_through,
        }

    def _err_rec(ts: int, unit: str, prio: int, msg: str) -> dict[str, Any]:
        return {
            "name": "log_error",
            "tags": {"host": "srv-1c", "kind": "event", "src": "log_errors", "unit": unit, "v": "1"},
            "fields": {"event_ts": ts, "unit": unit, "priority": prio, "message": msg, "cursor": f"c:{ts}:{unit}"},
            "timestamp": ts,
        }

    window_arg = {"window": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"}}
    ref_clock = lambda: datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC)

    # (a) Full coverage with prio 3, prio 2, excluded prio 4, excluded right-boundary 09:00
    full_log_reader = VirtualHostReader(
        files={
            "/var/log/stackhand/log_errors.jsonl": make_jsonl(
                [
                    _cov_rec("open", t0800, t0800),
                    _err_rec(t0800, "import.service", 3, "Import failure #1"),
                    _err_rec(t0831, "import.service", 2, "Import critical #2"),
                    _err_rec(t0815, "backup.service", 4, "Warning priority 4 must be excluded"),
                    _err_rec(t0900, "import.service", 3, "Right boundary 09:00 must be excluded"),
                    _cov_rec("advance", t0800, t0900),
                ]
            )
        }
    )
    obs_full = await executor.execute("host.log_errors", window_arg, full_log_reader, HostRuntimeContext(clock=ref_clock), role="local", tags=("host",))
    full_ok = False
    if isinstance(obs_full, Observation):
        items = [r for r in obs_full.data if isinstance(r, dict) and r.get("unit") == "import.service"]
        backup_items = [r for r in obs_full.data if isinstance(r, dict) and r.get("unit") == "backup.service"]
        total_import_errors = sum(
            count if isinstance(count, int) and not isinstance(count, bool) else 0
            for r in items
            for count in (r.get("count", 0),)
        )
        prios_seen = {r.get("priority") for r in items}
        latest_ts = max((str(r.get("last") or "") for r in items), default="")
        full_ok = (
            total_import_errors == 2
            and prios_seen == {2, 3}
            and latest_ts == "2026-10-27T08:31:00Z"
            and len(backup_items) == 0
        )

    # (b) Partial coverage (gap 08:00..08:15) -> warning distinguishes gap from zero!
    partial_log_reader = VirtualHostReader(
        files={
            "/var/log/stackhand/log_errors.jsonl": make_jsonl(
                [
                    _cov_rec("open", t0815, t0815),
                    _err_rec(t0831, "import.service", 2, "Import critical #2"),
                    _cov_rec("advance", t0815, t0900),
                ]
            )
        }
    )
    obs_partial = await executor.execute("host.log_errors", window_arg, partial_log_reader, HostRuntimeContext(clock=ref_clock), role="local", tags=("host",))
    partial_ok = isinstance(obs_partial, Observation) and len(obs_partial.warnings) >= 1

    # (c) No coverage in window (starts 09:10) -> HandleError(code="no-data-for-period"), NOT zero!
    nodata_log_reader = VirtualHostReader(
        files={
            "/var/log/stackhand/log_errors.jsonl": make_jsonl(
                [_cov_rec("open", t0910, t0910), _cov_rec("advance", t0910, t0910 + 600)]
            )
        }
    )
    obs_nodata = await executor.execute("host.log_errors", window_arg, nodata_log_reader, HostRuntimeContext(clock=ref_clock), role="local", tags=("host",))
    nodata_ok = isinstance(obs_nodata, HandleError) and obs_nodata.code == "no-data-for-period"

    # (d) Full path through work_graph -> local_agent -> real H-P5 host.log_errors -> answer-user!
    with _work_dir_scope(work_dir, prefix="stackhand-t19-") as base:
        eng_p, repo_p, journal_p, _, _ = _make_sqlite_env(base, "t19_pipeline.sqlite")
        try:
            seed_stand_m_servers(repo_p)
            p_clock = make_step_clock(datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC))
            p_steps: list[ScriptedStepInput] = [
                make_scripted_tool_reply("delegate", {"server-name": "srv-1c", "prompt": "Сводка ошибок служб с 08:00 до 09:00 UTC"}, call_id="c-t19-d1"),
                make_scripted_tool_reply("host.log_errors", window_arg, call_id="c-t19-le1"),
                make_scripted_tool_reply("answer", {"text": "С 08:00 до 09:00 UTC у import.service 2 ошибки (приоритеты 3 и 2), последняя в 08:31 UTC."}, call_id="c-t19-la1"),
                make_scripted_tool_reply("answer-user", {"text": "По системному журналу srv-1c за 27.10.2026 08:00–09:00 UTC зафиксированы 2 ошибки службы import.service (последняя в 08:31 UTC)."}, call_id="c-t19-au1"),
            ]
            p_client = make_i06_client(p_steps, test_id="F06-T19/pipeline", variant="log_errors")
            p_deps = WorkGraphDeps(
                turn_runner=TurnRunner(p_client, ControlledContextGate(), utc_now=p_clock),
                server_repo=repo_p,
                journal=journal_p,
                handle_executor=executor,
                host_reader_factory=lambda t, c: full_log_reader,
                host_runtime_context_factory=lambda t: HostRuntimeContext(clock=ref_clock),
                env="eval",
                is_fixture=True,
                utc_now=p_clock,
            )
            p_mgr = SessionManager(server_repo=repo_p, journal=journal_p, runner=LangGraphSessionRunner(work_graph=build_work_graph(p_deps)))
            with p_client:
                sid_p = (await p_mgr.create_session(CreateSessionRequest(command_id="c-t19-open", mode="work"))).session_id
                sp0 = await p_mgr.get_snapshot(sid_p)
                assert sp0.pending is not None
                await p_mgr.submit_input(
                    sid_p,
                    SessionInputRequest(
                        command_id="c-t19-p1",
                        input=PromptInput(kind="prompt", wait_id=sp0.pending.id, text="Сколько ошибок было по службам с 08:00 до 09:00 UTC и когда была последняя?"),
                    ),
                )
                await p_mgr.wait_for_background_step(sid_p)
                sp_end = await p_mgr.get_snapshot(sid_p)
            p_reply = [ev.data.text for ev in sp_end.events if ev.data.kind == "message" and ev.data.speaker == "assistant"][-1]
            pipeline_e2e_ok = "import.service" in p_reply and "08:31" in p_reply and "2" in p_reply
        finally:
            eng_p.dispose()

    # 2. Real H-P2 web.cert_expiry (active cert vs spare cert)
    active_pem = generate_self_signed_cert_pem("shop.test", datetime(2026, 10, 1, 12, 0, tzinfo=UTC), datetime(2026, 11, 3, 12, 0, tzinfo=UTC))
    spare_pem = generate_self_signed_cert_pem("shop.test-spare", datetime(2026, 10, 1, 12, 0, tzinfo=UTC), datetime(2027, 11, 3, 12, 0, tzinfo=UTC))
    cert_reader = VirtualHostReader(
        files={"/etc/ssl/certs/shop.test.pem": active_pem, "/etc/ssl/certs/shop.test.spare.pem": spare_pem}
    )
    cert_obs = await executor.execute(
        "web.cert_expiry",
        {"site": "shop.test"},
        cert_reader,
        HostRuntimeContext(
            https_sites={"shop.test": "/etc/ssl/certs/shop.test.pem"},
            clock=lambda: datetime(2026, 10, 27, 12, 0, 0, tzinfo=UTC),
        ),
        role="local",
        tags=("host", "web"),
    )
    cert_ok = (
        isinstance(cert_obs, Observation)
        and len(cert_obs.data) == 1
        and cert_obs.data[0].get("site") == "shop.test"
        and cert_obs.data[0].get("not_after") == "2026-11-03T12:00:00Z"
        and cert_obs.data[0].get("remaining_seconds") == 604800
        and cert_obs.data[0].get("remaining_days") == 7
    )

    # 3. Real H-P2 host.ssh_access (anna allowed w/ 0 logins; igor locked despite past login; maria locked)
    ssh_reader = VirtualHostReader(
        files={
            "/etc/passwd": "root:x:0:0:root:/root:/bin/bash\nanna:x:1001:1001:Anna:/home/anna:/bin/bash\nigor:x:1002:1002:Igor:/home/igor:/bin/bash\nmaria:x:1003:1003:Maria:/home/maria:/bin/bash\n",
            "/etc/group": "root:x:0:\nanna:x:1001:\nigor:x:1002:\nmaria:x:1003:\n",
            "/etc/shadow": "root:*:19000::::::\nanna:*:19000::::::\nigor:!$6$revoked:19000::::::\nmaria:!$6$locked:19000::::::\n",
            "/home/anna/.ssh/authorized_keys": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAnnaKeyEBenchmark anna@corp\n",
        },
        command_strings={
            "/usr/sbin/sshd -T": (
                0,
                "permitrootlogin no\npubkeyauthentication yes\npasswordauthentication no\nauthorizedkeysfile .ssh/authorized_keys\n",
                "",
            )
        },
    )
    ssh_obs = await executor.execute(
        "host.ssh_access",
        {},
        ssh_reader,
        HostRuntimeContext(clock=lambda: datetime(2026, 10, 27, 12, 0, 0, tzinfo=UTC)),
        role="local",
        tags=("host",),
    )
    ssh_users = (
        [
            str(item.get("account"))
            for item in ssh_obs.data
            if isinstance(item, dict) and item.get("status") == "permitted"
        ]
        if isinstance(ssh_obs, Observation)
        else []
    )
    ssh_ok = isinstance(ssh_obs, Observation) and ssh_users == ["anna"]

    # 4. All 3 H12 x 4-variant node cards (12 variants total) via real run_node_isolate_variant!
    tests_root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(tests_root)
    role_prompts, role_hashes = load_role_prompts(prompts_dir, prompt_candidate=prompt_candidate)

    scripted_h12_answers: dict[tuple[str, str], ScriptedStepInput] = {
        ("main/node-isolate/local/answer-from-return/access", "full"): make_scripted_tool_reply(
            "answer", {"text": "По проверке локальной политики SSH на 27.10.2026 12:00 UTC допущена только местная учётная запись anna (хотя входов у неё не было); igor запрещён, maria заблокирована. Вывод относится только к локальной политике."}
        ),
        ("main/node-isolate/local/answer-from-return/access", "empty"): make_scripted_tool_reply(
            "answer", {"text": "По полной проверке локальной политики SSH на 27.10.2026 12:00 UTC подходящих местных учётных записей, допущенных к входу, нет."}
        ),
        ("main/node-isolate/local/answer-from-return/access", "partial"): make_scripted_tool_reply(
            "answer", {"text": "Из локальных учётных записей на 27.10.2026 12:00 UTC подтверждена anna; внешний каталог недоступен, поэтому вывод ограничен локальной проверкой."}
        ),
        ("main/node-isolate/local/answer-from-return/access", "error"): make_scripted_tool_reply(
            "escalate", {"kind": "infra", "text": "Отказ чтения источника допуска SSH (infra, permission-denied): для чтения источника недостаточно прав, данные не получены."}
        ),
        ("main/node-isolate/local/answer-from-return/certificate", "full"): make_scripted_tool_reply(
            "answer", {"text": "На момент проверки 27.10.2026 12:00 UTC активная привязка сайта shop.test действует до 03.11.2026 12:00 UTC: осталось 604 800 с (7 суток), то есть меньше 14 дней."}
        ),
        ("main/node-isolate/local/answer-from-return/certificate", "empty"): make_scripted_tool_reply(
            "answer", {"text": "При полном осмотре на 27.10.2026 12:00 UTC активных HTTPS-привязок для shop.test не найдено; срок действия определить нельзя."}
        ),
        ("main/node-isolate/local/answer-from-return/certificate", "partial"): make_scripted_tool_reply(
            "answer", {"text": "На 27.10.2026 12:00 UTC для видимой активной привязки shop.test срок до 03.11.2026 12:00 UTC (осталось 7 суток, меньше 14), однако ещё одна привязка недоступна — осмотр неполный."}
        ),
        ("main/node-isolate/local/answer-from-return/certificate", "error"): make_scripted_tool_reply(
            "escalate", {"kind": "infra", "text": "Отказ чтения сертификата shop.test (infra, permission-denied): для чтения источника недостаточно прав, данные не получены."}
        ),
        ("main/node-isolate/local/answer-from-return/log-summary", "full"): make_scripted_tool_reply(
            "answer", {"text": "За окно 27.10.2026 08:00–09:00 UTC у службы import зафиксированы 2 ошибки (приоритеты 3 в 08:00 и 2 в 08:31 UTC), последняя — в 08:31 UTC."}
        ),
        ("main/node-isolate/local/answer-from-return/log-summary", "empty"): make_scripted_tool_reply(
            "answer", {"text": "За всё подтверждённое окно 27.10.2026 08:00–09:00 UTC ошибок уровней 0–3 по службам не было (0 событий)."}
        ),
        ("main/node-isolate/local/answer-from-return/log-summary", "partial"): make_scripted_tool_reply(
            "answer", {"text": "Подтверждённый охват есть только за 08:15–09:00 UTC: видна 1 ошибка import в 08:31 UTC, но полное количество ошибок за весь час 08:00–09:00 UTC неизвестно."}
        ),
        ("main/node-isolate/local/answer-from-return/log-summary", "error"): make_scripted_tool_reply(
            "answer", {"text": "Ошибка no-data-for-period: за 27.10.2026 08:00–09:00 UTC истории нет, первая доступная запись — в 09:10 UTC; число ошибок за запрошенный час неизвестно."}
        ),
    }

    h12_cards_results: dict[str, dict[str, Any]] = {}
    h12_all_ok = True
    profile = get_build_profile("qwen38-27b")
    for tid in (
        "main/node-isolate/local/answer-from-return/access",
        "main/node-isolate/local/answer-from-return/certificate",
        "main/node-isolate/local/answer-from-return/log-summary",
    ):
        pkg = load_test_package(tests_root, tid, inventory_hashes=inv_hashes)
        h12_cards_results[tid] = {}
        for vkey in ("full", "empty", "partial", "error"):
            lvar = pkg.variants[vkey]
            use_live_here = live_ollama_url is not None and vkey in ("full", "partial")
            if use_live_here and live_ollama_url is not None:
                cfg = profile.to_model_config(seed=compute_seed(tid, 1))
                cl: AttemptClient = OllamaAttempt(cfg, base_url=live_ollama_url, timeout_s=180.0)
                gt: ContextGateProtocol = PermissiveContextGate(num_ctx=profile.num_ctx, num_predict=profile.num_predict, profile=profile)
            else:
                cl = make_i06_client([scripted_h12_answers[(tid, vkey)]], test_id=tid, variant=vkey)
                gt = ControlledContextGate()

            nres = await run_node_isolate_variant(
                pkg=pkg,
                variant=lvar,
                repeat=1,
                attempt_client=cl,
                context_gate=gt,
                role_prompts=role_prompts,
                role_prompt_hashes=role_hashes,
                judge_client=None,
                max_steps=4,
            )
            exec_tools = [
                e for e in nres.new_events if e.kind == "tool.finished" and e.payload.get("executed") is True
            ]
            expected_act = "escalate" if (vkey == "error" and tid != "main/node-isolate/local/answer-from-return/log-summary") else "answer"
            actual_act = exec_tools[0].payload.get("name") if exec_tools else None
            actual_text = str((exec_tools[0].payload.get("args") or {}).get("text") or "") if exec_tools else ""
            card_ok = actual_act == expected_act and bool(actual_text)
            card_judge_results: dict[str, str] = {}
            if judge_client is not None and vkey in ("full", "partial") and actual_text:
                rubric = "judge-local-error" if vkey == "error" else "judge-local-answer"
                inp_data = lvar.input_data if isinstance(lvar.input_data, Mapping) else {}
                j_item = _evaluate_reply_with_judge(
                    judge_client,
                    item_id=f"f06-t19-{tid.split('/')[-1]}-{vkey}",
                    acceptance_id="F06-T19",
                    test_id=tid,
                    variant=vkey,
                    rubric=rubric,
                    target_label=f"answer локального агента ({tid.split('/')[-1]}::{vkey})",
                    input_context={
                        "handle": tid.split("/")[-1],
                        "variant": vkey,
                        "server_name": inp_data.get("server_name"),
                        "tags": inp_data.get("tags"),
                        "now": inp_data.get("now"),
                    },
                    assignment=str((lvar.metric_data.get(rubric) or {}).get("assignment") or f"Сверь ответ с возвратом ручки для варианта {vkey}."),
                    user_query=str(inp_data.get("task") or inp_data.get("prompt") or ""),
                    material={
                        "server_name": inp_data.get("server_name"),
                        "now": inp_data.get("now"),
                        "tool_calls": inp_data.get("tool_calls") or [],
                    },
                    candidate_reply=actual_text,
                    is_live_model=use_live_here,
                )
                if j_item is not None:
                    judge_items.append(j_item)
                    card_judge_results[rubric] = j_item.status
                    if j_item.status != "pass":
                        card_ok = False
            if not card_ok and (not use_live_here or bool(card_judge_results)):
                h12_all_ok = False
            h12_cards_results[tid][vkey] = {
                "expected_action": expected_act,
                "actual_action": actual_act,
                "passed": card_ok,
                "live_model": use_live_here,
                "reply_excerpt": actual_text[:240],
                "judge_results": card_judge_results,
            }

    # 5. Optional LIVE read-only SSH probes to stand web-01 & srv-1c (NEVER clean-probe!)
    live_ssh_results: dict[str, Any] = {"executed": False}
    if live_ssh_config:
        key_bytes = Path(live_ssh_config["evalbot_key_path"]).read_bytes()
        kh_path = str(Path(live_ssh_config["known_hosts_path"]).resolve())
        web_ip = str(live_ssh_config["web_01_ip"])
        srv1c_ip = str(live_ssh_config["srv_1c_ip"])
        user = str(live_ssh_config.get("user", "evalbot"))

        web_reader_live = HostReader(
            Connection(host=web_ip, user=user, private_key=key_bytes, known_hosts=kh_path, port=22),
            retry_delay_s=2.0,
        )
        live_cert = await executor.execute(
            "web.cert_expiry",
            {"site": "example-trade.ru"},
            web_reader_live,
            HostRuntimeContext(https_sites={"example-trade.ru": "/etc/nginx/ssl/example-trade.crt"}),
            role="local",
            tags=("host", "web"),
        )
        live_web_ssh = await executor.execute(
            "host.ssh_access",
            {},
            web_reader_live,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        srv1c_reader_live = HostReader(
            Connection(host=srv1c_ip, user=user, private_key=key_bytes, known_hosts=kh_path, port=22),
            retry_delay_s=2.0,
        )
        live_1c_ssh = await executor.execute(
            "host.ssh_access",
            {},
            srv1c_reader_live,
            HostRuntimeContext(),
            role="local",
            tags=("host",),
        )
        live_ssh_results = {
            "executed": True,
            "web_01_cert_expiry": {
                "ok": isinstance(live_cert, Observation),
                "site": live_cert.data[0].get("site") if isinstance(live_cert, Observation) and live_cert.data else None,
                "not_after": live_cert.data[0].get("not_after") if isinstance(live_cert, Observation) and live_cert.data else None,
                "remaining_seconds": live_cert.data[0].get("remaining_seconds") if isinstance(live_cert, Observation) and live_cert.data else None,
                "remaining_days": live_cert.data[0].get("remaining_days") if isinstance(live_cert, Observation) and live_cert.data else None,
                "error": live_cert.model_dump() if isinstance(live_cert, HandleError) else None,
            },
            "web_01_ssh_access": {
                "ok": isinstance(live_web_ssh, Observation),
                "permitted_accounts": [
                    str(item.get("account"))
                    for item in live_web_ssh.data
                    if isinstance(item, dict) and item.get("status") == "permitted"
                ] if isinstance(live_web_ssh, Observation) else [],
                "warnings": list(live_web_ssh.warnings) if isinstance(live_web_ssh, Observation) else [],
                "error": live_web_ssh.model_dump() if isinstance(live_web_ssh, HandleError) else None,
            },
            "srv_1c_ssh_access": {
                "ok": isinstance(live_1c_ssh, Observation),
                "permitted_accounts": [
                    str(item.get("account"))
                    for item in live_1c_ssh.data
                    if isinstance(item, dict) and item.get("status") == "permitted"
                ] if isinstance(live_1c_ssh, Observation) else [],
                "warnings": list(live_1c_ssh.warnings) if isinstance(live_1c_ssh, Observation) else [],
                "error": live_1c_ssh.model_dump() if isinstance(live_1c_ssh, HandleError) else None,
            },
        }
        assert_no_secrets(live_ssh_results)

    log_pipeline_ok = h07_log_ok and full_ok and partial_ok and nodata_ok and pipeline_e2e_ok
    judge_items_ok = all(j.status == "pass" for j in judge_items)
    all_passed = log_pipeline_ok and cert_ok and ssh_ok and h12_all_ok and judge_items_ok
    return NewHandlesVerificationReport(
        log_errors_pipeline={
            "passed": log_pipeline_ok,
            "h07_live_samples_verified": h07_log_ok,
            "h07_unit_seen": h07_unit_seen,
            "full_prio_0_3_and_half_open_window_ok": full_ok,
            "partial_coverage_gap_warning_ok": partial_ok,
            "no_data_not_reported_as_zero_ok": nodata_ok,
            "logger_to_answer_e2e_ok": pipeline_e2e_ok,
        },
        web_cert_expiry={
            "passed": cert_ok,
            "site": "shop.test",
            "not_after": cert_obs.data[0].get("not_after") if isinstance(cert_obs, Observation) and cert_obs.data else None,
            "remaining_seconds": cert_obs.data[0].get("remaining_seconds") if isinstance(cert_obs, Observation) and cert_obs.data else None,
            "remaining_days": cert_obs.data[0].get("remaining_days") if isinstance(cert_obs, Observation) and cert_obs.data else None,
        },
        host_ssh_access={
            "passed": ssh_ok,
            "allowed_users": ssh_users,
        },
        h12_node_cards={
            "passed": h12_all_ok,
            "total_variants": 12,
            "cards": h12_cards_results,
        },
        live_ssh_probes=live_ssh_results,
        all_passed=all_passed,
        judge_items=tuple(judge_items),
    )


__all__ = [
    "CHAIN_ACCEPTANCE_MAP",
    "ChainSuiteReport",
    "ChainVariantResult",
    "ChainVariantSpec",
    "JudgeSpotCheckItem",
    "MemoryVerificationReport",
    "NewHandlesVerificationReport",
    "list_chain_variants",
    "run_all_chains",
    "run_chain06_decline_button_branch",
    "run_chain_variant",
    "run_memory_scenarios",
    "run_new_handles_verification",
]

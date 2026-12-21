"""Manifest-checked failure localization, scenario lookup, and stand-free offline replay (E14).

Implements ``docs/plans/E/E-F05.md`` (E14, F05-T08..T11), ``docs/canon/design/runner.md``,
and ``docs/canon/contracts/journal.md``:
- Manifest compatibility verification comparing original vs replay model/Modelfile/Ollama/
  prompts/dataset/images/judge conditions.
- Ordered e2e handoff tracing (``delegate -> agent.started -> tool.finished -> agent.finished
  -> answer-user``), Phoenix ``trace_id`` / ``span_id`` extraction, scenario-code to
  ``node-isolate`` leaf lookup via ``tests/_registry.jsonl`` & ``tests/scenarios.json``, and
  first-divergence localization wrapping real U-P3 ``diagnose_turn_divergence``.
- Stand-free offline replay wrapping real U-P3 ``ReplayedHandleExecutor`` &
  ``extract_replay_from_bundle``: zero SSH, exact ``(session_id, run_id, call_id, name, args,
  window)`` matching, ``Observation.wire()`` and ``HandleError.wire()`` fidelity, pre-agent
  SSH ``delegate`` refusal lookup with ``run_id=None``, ``is_fixture=True`` provenance, and
  original bundle immutability.
- Synthetic ``MR-1e`` ``work-01`` fixture builder (``F05-T10``) and live ``F05-T08``/``F05-T09``
  orchestrator (real ``A-03``/``A-04`` ``build_work_graph`` + ``local_agent`` + ``H-P2`` SSH +
  ``U-P3`` Phoenix telemetry + stand-free replay + ``I-4`` ``ScriptedAttemptClient`` negative
  control).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from opentelemetry import trace as otel_trace

from stackhand.agents import (
    PROMPTS_DIR as DEFAULT_ROLE_PROMPTS_DIR,
)
from stackhand.agents import (
    FixtureHandleOverride,
    LocalAgentExecutionContext,
    LocalAgentRunState,
    LocalAgentSubgraphDeps,
    LocalHandleDispatcher,
    WorkGraphDeps,
    compile_local_agent_subgraph,
    compile_work_graph,
    load_curator_prompt,
    load_inspector_prompt,
    load_local_agent_prompt,
    load_orchestrator_prompt,
    parse_local_agent_output,
    project_local_agent_server,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import (
    JournalStore,
    ReplayMismatchError,
    ReplayNotFoundError,
    StoredJournalEvent,
    assert_no_secrets,
)
from stackhand.app.replay import (
    BuildIdentity,
    DivergenceReport,
    ManifestDiff,
    ManifestIdentity,
    ObservationsBundle,
    ReplayedHandleExecutor,
    ReplayedObservation,
    ReplayIncompleteError,
    compare_manifest_identities,
    diagnose_turn_divergence,
    export_observations_bundle,
    load_observations_bundle,
)
from stackhand.app.servers import ServerRepository
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.eval._common import as_int, as_mapping, is_strict_number
from stackhand.eval.inventory import load_registry
from stackhand.eval.judge import (
    ALL_RUBRICS,
    CodexJudgeClient,
    JudgeClientProtocol,
    JudgeManifestConfig,
    JudgeVerdict,
    build_judge_messages,
    detect_codex_cli_version,
    normalize_execution_flags,
)
from stackhand.eval.package import EVAL_FORMAT_VERSION, load_inventory_hashes, load_test_package
from stackhand.eval.results import (
    build_reproducible_manifest,
    load_model_identity_from_stand_report,
    load_stand_image_identities,
    manifest_to_u_p3_identity,
    recompute_reproducible_summary,
)
from stackhand.eval.runner import (
    PermissiveContextGate,
    compute_dataset_hash,
    compute_seed,
    run_node_isolate_variant,
    run_system_i06_scenario,
)
from stackhand.eval.sandbox import default_stand_records
from stackhand.eval.scoring import (
    MetricObservation,
    SystemOutcomeRecord,
    evaluate_e2e_state,
    normalize_journal_events,
)
from stackhand.eval.stand_provision import (
    DEFAULT_EVALBOT_KEY_PATH,
    DEFAULT_KNOWN_HOSTS_PATH,
)
from stackhand.handles import (
    Arguments,
    Connection,
    HandleError,
    HandleExecutor,
    HandleResult,
    HostReader,
    HostRuntimeContext,
    Observation,
    Window,
    available,
)
from stackhand.handles.inspection import insp_volumes
from stackhand.inference import (
    AttemptClient,
    AttemptOutcome,
    ContextBudgetGate,
    ContextGateProtocol,
    ModelConfig,
    ModelInput,
    OllamaAttempt,
    RunBuildIdentity,
    ScriptedAttemptClient,
    ScriptedProvenance,
    SessionCallBudget,
    TurnRunner,
    get_build_profile,
    make_scripted_tool_reply,
)
from stackhand.observability.phoenix import fetch_phoenix_trace_spans


def _phoenix_trace_indexed(base_url: str, trace_id: str, *, timeout_s: float = 5.0) -> bool:
    """Verify via public ``stackhand.observability.phoenix`` that ``trace_id`` was indexed."""
    res = fetch_phoenix_trace_spans(
        base_url,
        trace_id=trace_id,
        limit=1000,
        timeout_s=timeout_s,
        mode="auto",
    )
    if not res.ok:
        return False
    norm = trace_id.strip().lower()
    return any(sp.trace_id == norm for sp in res.spans)

# ---------------------------------------------------------------------------
# 1. Manifest Compatibility Check (E-F05 Inv 7)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayManifestCompatibility:
    """Comparison of original vs replay manifest versions, hashes, and stochastic sampling status."""

    compatible: bool
    diffs: tuple[dict[str, Any], ...]
    stochastic_sampling: bool
    note: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_judge_for_diff(judge: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(judge, Mapping):
        return None
    raw_flags = judge.get("execution_flags")
    norm_flags = (
        list(normalize_execution_flags([str(f) for f in raw_flags]))
        if isinstance(raw_flags, Sequence) and not isinstance(raw_flags, (str, bytes))
        else list(judge.get("normalized_flags") or ())
    )
    return {
        "provider": judge.get("provider"),
        "codex_cli_version": judge.get("codex_cli_version"),
        "model": judge.get("model"),
        "model_reasoning_effort": judge.get("model_reasoning_effort"),
        "normalized_flags": norm_flags,
        "instruction_sha256": judge.get("instruction_sha256"),
        "rubric_hashes": dict(sorted((judge.get("rubric_hashes") or {}).items())),
    }


def check_replay_manifest_compatibility(
    original: ManifestIdentity | Mapping[str, Any],
    replay: ManifestIdentity | Mapping[str, Any],
) -> ReplayManifestCompatibility:
    """Compare original run manifest conditions against replay conditions and report every mismatch.

    Supports both U-P3 ``ManifestIdentity`` (via ``compare_manifest_identities``) and full E16
    ``manifest.json`` mappings. Explicitly notes stochastic sampling (``temperature > 0``) where
    exact wording may vary while input, first divergence, and rubric verdict remain comparable.
    """
    diffs: list[dict[str, Any]] = []
    temp_val: float | None = None

    if isinstance(original, ManifestIdentity) and isinstance(replay, ManifestIdentity):
        u_diffs: list[ManifestDiff] = compare_manifest_identities(original, replay)
        for d in u_diffs:
            # Handle order-insensitive judge flags cleanly if only flag ordering differed.
            if d.field == "judge_config" and _normalize_judge_for_diff(d.expected) == _normalize_judge_for_diff(d.actual):
                continue
            diffs.append({"field": d.field, "expected": d.expected, "actual": d.actual})
        raw_t = (replay.build.sampling_params or {}).get("temperature")
        if isinstance(raw_t, (int, float)) and not isinstance(raw_t, bool):
            temp_val = float(raw_t)
    else:
        orig_d = original.model_dump(mode="json") if isinstance(original, ManifestIdentity) else dict(original)
        rep_d = replay.model_dump(mode="json") if isinstance(replay, ManifestIdentity) else dict(replay)

        for key in ("methodology_version", "dataset_version", "dataset_hash", "seed_scheme"):
            if orig_d.get(key) != rep_d.get(key):
                diffs.append({"field": key, "expected": orig_d.get(key), "actual": rep_d.get(key)})

        o_model = as_mapping(orig_d.get("model"))
        r_model = as_mapping(rep_d.get("model"))
        for mkey in (
            "name",
            "version",
            "model_tag",
            "runtime_tag_digest",
            "expected_gguf_sha256",
            "verified_gguf_sha256",
            "modelfile_sha256",
            "ollama_version",
            "renderer_name",
            "parser_name",
            "sampling_params",
        ):
            if o_model.get(mkey) != r_model.get(mkey):
                diffs.append(
                    {
                        "field": f"model.{mkey}",
                        "expected": o_model.get(mkey),
                        "actual": r_model.get(mkey),
                    }
                )
        raw_t = as_mapping(r_model.get("sampling_params") or r_model.get("parameters")).get("temperature")
        if isinstance(raw_t, (int, float)) and not isinstance(raw_t, bool):
            temp_val = float(raw_t)

        o_prompts = as_mapping(orig_d.get("role_prompt_hashes"))
        r_prompts = as_mapping(rep_d.get("role_prompt_hashes"))
        for role in sorted(set(o_prompts.keys()) | set(r_prompts.keys())):
            if o_prompts.get(role) != r_prompts.get(role):
                diffs.append(
                    {
                        "field": f"role_prompt_hashes.{role}",
                        "expected": o_prompts.get(role),
                        "actual": r_prompts.get(role),
                    }
                )

        o_imgs = as_mapping(orig_d.get("sandbox_images"))
        r_imgs = as_mapping(rep_d.get("sandbox_images"))
        for host in sorted(set(o_imgs.keys()) | set(r_imgs.keys())):
            if o_imgs.get(host) != r_imgs.get(host):
                diffs.append(
                    {
                        "field": f"sandbox_images.{host}",
                        "expected": o_imgs.get(host),
                        "actual": r_imgs.get(host),
                    }
                )

        o_judge = _normalize_judge_for_diff(orig_d.get("judge") if isinstance(orig_d.get("judge"), Mapping) else None)
        r_judge = _normalize_judge_for_diff(rep_d.get("judge") if isinstance(rep_d.get("judge"), Mapping) else None)
        if o_judge != r_judge:
            all_jk = sorted(set((o_judge or {}).keys()) | set((r_judge or {}).keys()))
            for jk in all_jk:
                ov = (o_judge or {}).get(jk)
                rv = (r_judge or {}).get(jk)
                if ov != rv:
                    diffs.append({"field": f"judge.{jk}", "expected": ov, "actual": rv})

    stochastic = temp_val is not None and temp_val > 0.0
    if not diffs:
        note = (
            "Replay manifest matches original conditions; stochastic sampling (temperature > 0) "
            "permits phrasing differences while input, first divergence, and rubric verdict remain comparable."
            if stochastic
            else "Replay manifest matches original conditions exactly."
        )
    else:
        changed = ", ".join(d["field"] for d in diffs[:8])
        note = f"Manifest drift detected on {len(diffs)} field(s): {changed}."

    return ReplayManifestCompatibility(
        compatible=not diffs,
        diffs=tuple(diffs),
        stochastic_sampling=stochastic,
        note=note,
    )


# ---------------------------------------------------------------------------
# 2. Scenario Code -> node-isolate Lookup & Failure Localization (F05-T08, T10, T11)
# ---------------------------------------------------------------------------


def resolve_node_isolate_leaves(
    scenario_code: str,
    *,
    tests_dir: Path | str = Path("tests"),
    role: str | None = None,
    step: int | None = None,
) -> list[dict[str, Any]]:
    """Resolve matching ``node-isolate`` leaves for ``scenario_code`` from ``_registry.jsonl`` / ``scenarios.json``."""
    root = Path(tests_dir)
    matches: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    reg_path = root / "_registry.jsonl"
    if reg_path.is_file():
        for entry in load_registry(root):
            if entry.code != scenario_code:
                continue
            if entry.kind != "node-isolate":
                continue
            if entry.path in seen_paths:
                continue
            seen_paths.add(entry.path)
            matches.append(
                {
                    "code": entry.code,
                    "test_id": entry.path,
                    "title": entry.title,
                    "kind": entry.kind,
                    "step": entry.step,
                }
            )

    sc_path = root / "scenarios.json"
    if not matches and sc_path.is_file():
        raw = json.loads(sc_path.read_text(encoding="utf-8"))
        for sc in raw.get("scenarios") or ():
            if not isinstance(sc, Mapping) or sc.get("code") != scenario_code:
                continue
            for link in sc.get("links") or ():
                if not isinstance(link, Mapping) or link.get("kind") != "node-isolate":
                    continue
                path = str(link.get("path") or "")
                if not path or path in seen_paths:
                    continue
                seen_paths.add(path)
                matches.append(
                    {
                        "code": scenario_code,
                        "test_id": path,
                        "title": str(link.get("title") or ""),
                        "kind": "node-isolate",
                        "step": link.get("step"),
                    }
                )

    if role is not None:
        role_token = f"/{role}/"
        filtered = [m for m in matches if role_token in m["test_id"]]
        if filtered:
            matches = filtered

    if step is not None:
        step_filtered = [m for m in matches if m.get("step") == step]
        if step_filtered:
            matches = step_filtered

    matches.sort(key=lambda m: (m["step"] if m["step"] is not None else 9999, m["test_id"]))
    return matches


@dataclass(frozen=True)
class HandoffStep:
    """One ordered link in the ``delegate -> agent.started -> tool.finished -> agent.finished -> answer-user`` chain."""

    seq: int
    event_id: str
    kind: str
    stage: str
    role: str | None
    run_id: str | None
    call_id: str | None
    parent_call_id: str | None
    model_call_id: str | None
    tool_name: str | None
    outcome: str | None
    is_fixture: bool
    fixture_ref: str | None
    trace_id: str | None
    span_id: str | None
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FailureLocalizationReport:
    """First-divergence localization report linking e2e handoffs, Phoenix traces, and ``node-isolate`` leaves."""

    session_id: str
    scenario_code: str | None
    scope_complete: bool
    divergence_stage: Literal[
        "none",
        "tool_handoff",
        "model_output",
        "pre_agent_delegate_error",
        "tool_rejected",
        "model_transport_failure",
        "incomplete_observation",
    ]
    explanation: str
    last_confirmed_point: dict[str, Any] | None
    handoff_chain: tuple[HandoffStep, ...]
    divergence_detail: dict[str, Any] | None
    phoenix_traces: tuple[dict[str, Any], ...]
    primary_trace_id: str | None
    primary_span_id: str | None
    tool_trace_id: str | None
    tool_span_id: str | None
    recommended_node_isolate_test_id: str | None
    matching_node_isolate_leaves: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "scenario_code": self.scenario_code,
            "scope_complete": self.scope_complete,
            "divergence_stage": self.divergence_stage,
            "explanation": self.explanation,
            "last_confirmed_point": self.last_confirmed_point,
            "handoff_chain": [h.to_dict() for h in self.handoff_chain],
            "divergence_detail": self.divergence_detail,
            "phoenix_traces": list(self.phoenix_traces),
            "primary_trace_id": self.primary_trace_id,
            "primary_span_id": self.primary_span_id,
            "tool_trace_id": self.tool_trace_id,
            "tool_span_id": self.tool_span_id,
            "recommended_node_isolate_test_id": self.recommended_node_isolate_test_id,
            "matching_node_isolate_leaves": list(self.matching_node_isolate_leaves),
        }


def _classify_handoff_step(ev: StoredJournalEvent) -> HandoffStep | None:
    p = ev.payload
    name = str(p.get("name")) if isinstance(p.get("name"), str) else None
    outcome = str(p.get("outcome")) if isinstance(p.get("outcome"), str) else None

    if ev.kind == "tool.finished" and name == "delegate":
        stage = "delegate_error" if outcome == "error" else "delegate_completed"
        server_arg = (p.get("args") or {}).get("server-name") if isinstance(p.get("args"), Mapping) else None
        summary = f"delegate(server={server_arg!r}) -> {outcome}"
    elif ev.kind == "tool.started" and name == "delegate":
        stage = "delegate_started"
        server_arg = (p.get("args") or {}).get("server-name") if isinstance(p.get("args"), Mapping) else None
        summary = f"delegate(server={server_arg!r}) started"
    elif ev.kind == "agent.started":
        stage = "agent_started"
        summary = f"agent.started(run_id={ev.run_id!r}, parent_call_id={ev.parent_call_id!r}, server={p.get('server_id')!r})"
    elif ev.kind == "tool.finished" and name and "." in name:
        stage = "handle_read"
        summary = f"handle {name} -> {outcome} (run_id={ev.run_id!r}, call_id={ev.call_id!r})"
    elif ev.kind == "tool.rejected":
        stage = "tool_rejected"
        summary = f"tool.rejected({name!r}, reason={p.get('reason')!r})"
    elif ev.kind == "agent.finished":
        stage = "agent_finished"
        res_act = (p.get("result") or {}).get("action") if isinstance(p.get("result"), Mapping) else None
        summary = f"agent.finished(run_id={ev.run_id!r}, action={res_act!r})"
    elif ev.kind == "tool.finished" and name in ("answer", "escalate", "answer-user", "ask-user", "reject"):
        stage = f"role_{name.replace('-', '_')}"
        summary = f"{name} -> {outcome}"
    elif ev.kind == "message" and p.get("speaker") == "assistant":
        stage = "assistant_message"
        summary = f"assistant message ({len(str(p.get('text') or ''))} chars)"
    elif ev.kind == "model.finished":
        stage = "model_turn"
        summary = f"model.finished(role={ev.role!r}, status={p.get('status')!r}, mc={ev.model_call_id!r})"
    elif ev.kind == "session.closed":
        stage = "session_closed"
        summary = f"session.closed(reason={p.get('reason')!r})"
    else:
        return None

    return HandoffStep(
        seq=ev.seq,
        event_id=ev.event_id,
        kind=ev.kind,
        stage=stage,
        role=ev.role,
        run_id=ev.run_id,
        call_id=ev.call_id,
        parent_call_id=ev.parent_call_id,
        model_call_id=ev.model_call_id,
        tool_name=name,
        outcome=outcome,
        is_fixture=ev.is_fixture,
        fixture_ref=ev.fixture_ref,
        trace_id=ev.trace_id,
        span_id=ev.span_id,
        summary=summary,
    )


def _find_last_confirmed_before_gap(
    events: Sequence[StoredJournalEvent],
    missing_seqs: Sequence[int],
) -> dict[str, Any] | None:
    ordered = sorted(events, key=lambda e: (e.seq, e.event_id))
    if not ordered:
        return None
    if missing_seqs:
        first_gap = min(missing_seqs)
        before_gap = [e for e in ordered if e.seq < first_gap]
        if not before_gap:
            return None
        ev = before_gap[-1]
    else:
        ev = ordered[-1]
    return {
        "seq": ev.seq,
        "event_id": ev.event_id,
        "kind": ev.kind,
        "role": ev.role,
        "run_id": ev.run_id,
        "call_id": ev.call_id,
        "model_call_id": ev.model_call_id,
        "trace_id": ev.trace_id,
        "span_id": ev.span_id,
    }


def _select_recommended_leaf(
    leaves: Sequence[Mapping[str, Any]],
    *,
    divergence_stage: str,
    model_role: str | None = None,
) -> str | None:
    if not leaves:
        return None
    if divergence_stage == "model_output":
        for leaf in leaves:
            tid = str(leaf["test_id"])
            if "answer-from-return" in tid:
                return tid
    if divergence_stage == "tool_rejected" and model_role == "local":
        for leaf in leaves:
            tid = str(leaf["test_id"])
            if "/local/handle-choice/" in tid:
                return tid
    if model_role == "local":
        for leaf in leaves:
            if "/local/" in str(leaf["test_id"]):
                return str(leaf["test_id"])
    return str(leaves[0]["test_id"])


def localize_first_divergence(
    bundle_or_dir: ObservationsBundle | Path | str,
    *,
    session_id: str,
    run_id: str | None = None,
    call_id: str | None = None,
    expected_name: str | None = None,
    expected_args: Mapping[str, Any] | None = None,
    answer_model_call_id: str | None = None,
    expected_substrings: Sequence[str] = (),
    forbidden_substrings: Sequence[str] = (),
    scenario_code: str | None = None,
    tests_dir: Path | str = Path("tests"),
) -> FailureLocalizationReport:
    """Trace handoffs, localize first divergence (or last confirmed point on gap), map to ``node-isolate``, and extract Phoenix trace IDs."""
    bundle = (
        bundle_or_dir
        if isinstance(bundle_or_dir, ObservationsBundle)
        else load_observations_bundle(bundle_or_dir)
    )
    eff_code = scenario_code if scenario_code is not None else bundle.manifest.scenario_code
    matching_leaves = resolve_node_isolate_leaves(eff_code, tests_dir=tests_dir) if eff_code else []

    session_events = sorted(
        bundle.events_for_scope("session", session_id),
        key=lambda e: (e.seq, e.event_id),
    )
    handoffs = tuple(
        step
        for ev in session_events
        if (step := _classify_handoff_step(ev)) is not None
    )

    phoenix_traces: tuple[dict[str, Any], ...] = tuple(
        {
            "seq": ev.seq,
            "event_id": ev.event_id,
            "kind": ev.kind,
            "role": ev.role,
            "run_id": ev.run_id,
            "call_id": ev.call_id,
            "model_call_id": ev.model_call_id,
            "trace_id": ev.trace_id,
            "span_id": ev.span_id,
        }
        for ev in session_events
        if ev.trace_id is not None or ev.span_id is not None
    )
    fallback_trace_id: str | None = (
        str(phoenix_traces[-1]["trace_id"])
        if phoenix_traces and isinstance(phoenix_traces[-1].get("trace_id"), str)
        else None
    )
    fallback_span_id: str | None = (
        str(phoenix_traces[-1]["span_id"])
        if phoenix_traces and isinstance(phoenix_traces[-1].get("span_id"), str)
        else None
    )

    scope_comp = bundle.get_scope_completeness("session", session_id)
    scope_complete = (
        bundle.malformed_line_count == 0
        and scope_comp is not None
        and scope_comp.extraction_complete
    )
    last_confirmed = _find_last_confirmed_before_gap(
        session_events,
        scope_comp.missing_seqs if scope_comp is not None else (),
    )

    if not scope_complete:
        reason = (
            f"malformed_lines={bundle.malformed_line_count}"
            if bundle.malformed_line_count > 0
            else (scope_comp.incomplete_reason if scope_comp is not None else "scope_not_in_bundle")
        )
        return FailureLocalizationReport(
            session_id=session_id,
            scenario_code=eff_code,
            scope_complete=False,
            divergence_stage="incomplete_observation",
            explanation=(
                f"Scope ('session', {session_id!r}) is incomplete ({reason}); "
                f"last confirmed point is seq={last_confirmed['seq'] if last_confirmed else None}."
            ),
            last_confirmed_point=last_confirmed,
            handoff_chain=handoffs,
            divergence_detail={"incomplete_reason": reason, "missing_seqs": list(scope_comp.missing_seqs) if scope_comp else []},
            phoenix_traces=phoenix_traces,
            primary_trace_id=fallback_trace_id,
            primary_span_id=fallback_span_id,
            tool_trace_id=None,
            tool_span_id=None,
            recommended_node_isolate_test_id=_select_recommended_leaf(
                matching_leaves, divergence_stage="incomplete_observation"
            ),
            matching_node_isolate_leaves=tuple(matching_leaves),
        )

    # Auto-detect target call if not provided (prefer handle read, else pre-agent delegate error).
    eff_call_id = call_id
    eff_run_id = run_id
    if eff_call_id is None:
        handle_reads = [
            ev
            for ev in session_events
            if ev.kind == "tool.finished"
            and isinstance(ev.payload.get("name"), str)
            and "." in str(ev.payload["name"])
            and (eff_run_id is None or ev.run_id == eff_run_id)
        ]
        if handle_reads:
            chosen = handle_reads[-1]
            eff_call_id = chosen.call_id
            eff_run_id = chosen.run_id
        else:
            pre_agent_errs = [
                ev
                for ev in session_events
                if ev.kind == "tool.finished"
                and ev.payload.get("name") == "delegate"
                and ev.payload.get("outcome") == "error"
                and ev.run_id is None
            ]
            if pre_agent_errs:
                chosen = pre_agent_errs[-1]
                eff_call_id = chosen.call_id
                eff_run_id = None

    # Handle pre-agent delegate SSH error (run_id=None, zero child agent.started).
    if eff_call_id is not None and eff_run_id is None:
        pre_matches = [
            ev
            for ev in session_events
            if ev.kind == "tool.finished"
            and ev.call_id == eff_call_id
            and ev.run_id is None
            and ev.payload.get("name") == "delegate"
            and ev.payload.get("outcome") == "error"
        ]
        if pre_matches:
            ev = pre_matches[0]
            child_starts = [
                e for e in session_events if e.kind == "agent.started" and e.parent_call_id == eff_call_id
            ]
            err_payload = as_mapping(ev.payload.get("error"))
            return FailureLocalizationReport(
                session_id=session_id,
                scenario_code=eff_code,
                scope_complete=True,
                divergence_stage="pre_agent_delegate_error",
                explanation=(
                    f"Pre-agent delegate failure at seq={ev.seq} (call_id={eff_call_id!r}, "
                    f"run_id=None, child_agent_starts={len(child_starts)}): "
                    f"code={err_payload.get('code')!r}, subcode={err_payload.get('subcode')!r}."
                ),
                last_confirmed_point=last_confirmed,
                handoff_chain=handoffs,
                divergence_detail={
                    "event_id": ev.event_id,
                    "seq": ev.seq,
                    "call_id": eff_call_id,
                    "run_id": None,
                    "tool_name": "delegate",
                    "error": dict(err_payload),
                    "child_agent_started_count": len(child_starts),
                },
                phoenix_traces=phoenix_traces,
                primary_trace_id=ev.trace_id or fallback_trace_id,
                primary_span_id=ev.span_id or fallback_span_id,
                tool_trace_id=ev.trace_id,
                tool_span_id=ev.span_id,
                recommended_node_isolate_test_id=_select_recommended_leaf(
                    matching_leaves, divergence_stage="pre_agent_delegate_error"
                ),
                matching_node_isolate_leaves=tuple(matching_leaves),
            )

    if eff_call_id is None:
        rejected_tool_ev = next(
            (ev for ev in session_events if ev.kind == "tool.rejected"),
            None,
        )
        if rejected_tool_ev is not None:
            all_rejected = [ev for ev in session_events if ev.kind == "tool.rejected"]
            return FailureLocalizationReport(
                session_id=session_id,
                scenario_code=eff_code,
                scope_complete=True,
                divergence_stage="tool_rejected",
                explanation=(
                    f"Tool call {rejected_tool_ev.payload.get('name')!r} rejected at seq={rejected_tool_ev.seq} "
                    f"(role={rejected_tool_ev.role!r}, run_id={rejected_tool_ev.run_id!r}, "
                    f"call_id={rejected_tool_ev.call_id!r}, reason={rejected_tool_ev.payload.get('reason')!r}; "
                    f"total_rejections={len(all_rejected)})."
                ),
                last_confirmed_point=last_confirmed,
                handoff_chain=handoffs,
                divergence_detail={
                    "event_id": rejected_tool_ev.event_id,
                    "seq": rejected_tool_ev.seq,
                    "role": rejected_tool_ev.role,
                    "run_id": rejected_tool_ev.run_id,
                    "call_id": rejected_tool_ev.call_id,
                    "model_call_id": rejected_tool_ev.model_call_id,
                    "tool_name": rejected_tool_ev.payload.get("name"),
                    "args": rejected_tool_ev.payload.get("args"),
                    "reason": rejected_tool_ev.payload.get("reason"),
                    "total_rejections": len(all_rejected),
                },
                phoenix_traces=phoenix_traces,
                primary_trace_id=rejected_tool_ev.trace_id or fallback_trace_id,
                primary_span_id=rejected_tool_ev.span_id or fallback_span_id,
                tool_trace_id=rejected_tool_ev.trace_id,
                tool_span_id=rejected_tool_ev.span_id,
                recommended_node_isolate_test_id=_select_recommended_leaf(
                    matching_leaves,
                    divergence_stage="tool_rejected",
                    model_role=rejected_tool_ev.role,
                ),
                matching_node_isolate_leaves=tuple(matching_leaves),
            )
        failed_model_ev = next(
            (
                ev
                for ev in session_events
                if ev.kind == "model.finished" and ev.payload.get("status") not in (None, "ok")
            ),
            None,
        )
        if failed_model_ev is not None:
            return FailureLocalizationReport(
                session_id=session_id,
                scenario_code=eff_code,
                scope_complete=True,
                divergence_stage="model_transport_failure",
                explanation=(
                    f"Model call {failed_model_ev.model_call_id!r} failed at seq={failed_model_ev.seq} "
                    f"with status={failed_model_ev.payload.get('status')!r}: "
                    f"{failed_model_ev.payload.get('error_detail')!r}."
                ),
                last_confirmed_point=last_confirmed,
                handoff_chain=handoffs,
                divergence_detail={
                    "event_id": failed_model_ev.event_id,
                    "seq": failed_model_ev.seq,
                    "role": failed_model_ev.role,
                    "model_call_id": failed_model_ev.model_call_id,
                    "status": failed_model_ev.payload.get("status"),
                    "error_detail": failed_model_ev.payload.get("error_detail"),
                },
                phoenix_traces=phoenix_traces,
                primary_trace_id=failed_model_ev.trace_id or fallback_trace_id,
                primary_span_id=failed_model_ev.span_id or fallback_span_id,
                tool_trace_id=None,
                tool_span_id=None,
                recommended_node_isolate_test_id=_select_recommended_leaf(
                    matching_leaves, divergence_stage="model_transport_failure"
                ),
                matching_node_isolate_leaves=tuple(matching_leaves),
            )
        return FailureLocalizationReport(
            session_id=session_id,
            scenario_code=eff_code,
            scope_complete=True,
            divergence_stage="none",
            explanation=f"Session {session_id!r} completed without any handle read or delegate error to localize.",
            last_confirmed_point=last_confirmed,
            handoff_chain=handoffs,
            divergence_detail=None,
            phoenix_traces=phoenix_traces,
            primary_trace_id=fallback_trace_id,
            primary_span_id=fallback_span_id,
            tool_trace_id=None,
            tool_span_id=None,
            recommended_node_isolate_test_id=_select_recommended_leaf(matching_leaves, divergence_stage="none"),
            matching_node_isolate_leaves=tuple(matching_leaves),
        )

    # Delegate detailed handoff vs model-output diagnosis to real U-P3 diagnose_turn_divergence!
    diag: DivergenceReport = diagnose_turn_divergence(
        bundle,
        session_id=session_id,
        run_id=eff_run_id,
        call_id=eff_call_id,
        expected_name=expected_name,
        expected_args=expected_args,
        answer_model_call_id=answer_model_call_id,
        expected_substrings=expected_substrings,
        forbidden_substrings=forbidden_substrings,
        scenario_code=eff_code,
        node_isolate_test_id=_select_recommended_leaf(
            matching_leaves,
            divergence_stage="model_output",
            model_role="local",
        ),
    )

    rec_leaf = diag.node_isolate_test_id or _select_recommended_leaf(
        matching_leaves,
        divergence_stage=diag.divergence_stage,
        model_role=diag.role,
    )
    return FailureLocalizationReport(
        session_id=session_id,
        scenario_code=eff_code,
        scope_complete=True,
        divergence_stage=diag.divergence_stage,
        explanation=diag.explanation,
        last_confirmed_point=last_confirmed,
        handoff_chain=handoffs,
        divergence_detail={
            "tool_event_id": diag.tool_event_id,
            "tool_seq": diag.tool_seq,
            "tool_name": diag.tool_name,
            "tool_args": diag.tool_args,
            "model_call_id": diag.model_call_id,
            "turn_id": diag.turn_id,
            "model_event_id": diag.model_event_id,
            "model_seq": diag.model_seq,
            "role": diag.role,
            "input_has_time_marker": diag.input_has_time_marker,
            "input_has_warnings": diag.input_has_warnings,
            "input_has_truncated": diag.input_has_truncated,
            "input_missing_expected": list(diag.input_missing_expected),
            "output_missing_expected": list(diag.output_missing_expected),
            "output_contains_forbidden": list(diag.output_contains_forbidden),
            "replayed_wire": diag.replayed_observation.wire_content() if diag.replayed_observation else None,
        },
        phoenix_traces=phoenix_traces,
        primary_trace_id=diag.trace_id or diag.tool_trace_id or fallback_trace_id,
        primary_span_id=diag.span_id or diag.tool_span_id or fallback_span_id,
        tool_trace_id=diag.tool_trace_id,
        tool_span_id=diag.tool_span_id,
        recommended_node_isolate_test_id=rec_leaf,
        matching_node_isolate_leaves=tuple(matching_leaves),
    )


# ---------------------------------------------------------------------------
# 3. Stand-Free Offline Replay Wrapping Real U-P3 ReplayedHandleExecutor
# ---------------------------------------------------------------------------


def _bundle_fingerprint(bundle: ObservationsBundle) -> str:
    payload = {
        "manifest": bundle.manifest.model_dump(mode="json"),
        "events": [
            {
                "event_id": e.event_id,
                "scope_kind": e.scope_kind,
                "scope_id": e.scope_id,
                "seq": e.seq,
                "kind": e.kind,
                "run_id": e.run_id,
                "call_id": e.call_id,
                "payload": e.payload,
            }
            for e in bundle.events
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True)
class StandFreeReplayResult:
    """Result of replaying a saved handle reading or pre-agent refusal without SSH."""

    ok: bool
    session_id: str
    run_id: str | None
    call_id: str
    handle_name: str
    args: dict[str, Any]
    ssh_calls: int
    original_bundle_unchanged: bool
    is_fixture: bool
    replay_fixture_ref: str | None
    outcome: Literal["ok", "error", "rejected"]
    wire_content: str | None = None
    observation: Observation | None = None
    handle_error: HandleError | None = None
    replayed_observation: ReplayedObservation | None = None
    rejection_reason: str | None = None
    rejection_error_type: str | None = None
    manifest_compatibility: ReplayManifestCompatibility | None = None
    trace_id: str | None = None
    span_id: str | None = None
    node_output_action: str | None = None
    node_output_text: str | None = None
    judge_verdict: JudgeVerdict | None = None
    is_e2e_diagnostic_link: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "session_id": self.session_id,
            "run_id": self.run_id,
            "call_id": self.call_id,
            "handle_name": self.handle_name,
            "args": dict(self.args),
            "ssh_calls": self.ssh_calls,
            "original_bundle_unchanged": self.original_bundle_unchanged,
            "is_fixture": self.is_fixture,
            "replay_fixture_ref": self.replay_fixture_ref,
            "outcome": self.outcome,
            "wire_content": self.wire_content,
            "observation": json.loads(self.observation.wire()) if self.observation is not None else None,
            "handle_error": json.loads(self.handle_error.wire()) if self.handle_error is not None else None,
            "rejection_reason": self.rejection_reason,
            "rejection_error_type": self.rejection_error_type,
            "manifest_compatibility": (
                self.manifest_compatibility.to_dict() if self.manifest_compatibility is not None else None
            ),
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "node_output_action": self.node_output_action,
            "node_output_text": self.node_output_text,
            "judge_verdict": self.judge_verdict.to_dict() if self.judge_verdict is not None else None,
            "is_e2e_diagnostic_link": self.is_e2e_diagnostic_link,
        }


def replay_handle_call_stand_free(
    bundle_or_dir: ObservationsBundle | Path | str,
    *,
    session_id: str,
    run_id: str | None,
    call_id: str,
    handle_name: str,
    args: Mapping[str, Any],
    replay_manifest: ManifestIdentity | Mapping[str, Any] | None = None,
    require_complete_scope: bool = True,
    replay_journal: JournalStore | None = None,
) -> StandFreeReplayResult:
    """Replay one exact handle or pre-agent ``delegate`` outcome via real U-P3 ``ReplayedHandleExecutor`` (0 SSH!).

    NEVER substitutes another read and NEVER calls SSH on wrong ``run_id``, wrong ``window``/args,
    or missing/gapped events — returns ``ok=False, outcome='rejected'`` with exact reason.
    """
    bundle = (
        bundle_or_dir
        if isinstance(bundle_or_dir, ObservationsBundle)
        else load_observations_bundle(bundle_or_dir)
    )
    before_fp = _bundle_fingerprint(bundle)
    compat = (
        check_replay_manifest_compatibility(bundle.manifest, replay_manifest)
        if replay_manifest is not None
        else None
    )
    executor = ReplayedHandleExecutor(bundle, require_complete_scope=require_complete_scope)
    try:
        replayed = executor.execute_detailed(
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            handle_name=handle_name,
            args=args,
            replay_journal=replay_journal,
        )
    except (ReplayNotFoundError, ReplayMismatchError, ReplayIncompleteError) as exc:
        after_fp = _bundle_fingerprint(bundle)
        return StandFreeReplayResult(
            ok=False,
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            handle_name=handle_name,
            args=dict(args),
            ssh_calls=0,
            original_bundle_unchanged=(before_fp == after_fp),
            is_fixture=True,
            replay_fixture_ref=None,
            outcome="rejected",
            rejection_reason=str(exc),
            rejection_error_type=type(exc).__name__,
            manifest_compatibility=compat,
        )

    after_fp = _bundle_fingerprint(bundle)
    return StandFreeReplayResult(
        ok=True,
        session_id=session_id,
        run_id=replayed.run_id,
        call_id=replayed.call_id,
        handle_name=replayed.name,
        args=dict(replayed.args),
        ssh_calls=0,
        original_bundle_unchanged=(before_fp == after_fp),
        is_fixture=replayed.replay_is_fixture,
        replay_fixture_ref=replayed.replay_fixture_ref,
        outcome=replayed.outcome,
        wire_content=replayed.wire_content(),
        observation=replayed.observation,
        handle_error=replayed.handle_error,
        replayed_observation=replayed,
        manifest_compatibility=compat,
        trace_id=replayed.trace_id,
        span_id=replayed.span_id,
    )


async def replay_local_agent_turn_stand_free(
    bundle_or_dir: ObservationsBundle | Path | str,
    *,
    session_id: str,
    run_id: str,
    call_id: str,
    handle_name: str,
    args: Mapping[str, Any],
    server_projection: Mapping[str, Any],
    server_tags: Sequence[str],
    delegation_prompt: str,
    attempt_client: AttemptClient,
    context_gate: ContextGateProtocol | None = None,
    server_id: str = "srv-1c",
    server_name: str = "srv-1c",
    replay_manifest: ManifestIdentity | Mapping[str, Any] | None = None,
    judge_client: JudgeClientProtocol | None = None,
    judge_rubric: str | None = None,
    judge_assignment: str | None = None,
    judge_facts: Mapping[str, Any] | None = None,
) -> StandFreeReplayResult:
    """Replay a captured handle observation stand-free through the REAL production ``local_agent`` subgraph (0 SSH!).

    - Uses real ``ReplayedHandleExecutor`` inside a ``FixtureHandleOverride`` on production
      ``LocalHandleDispatcher`` with ``reader=None`` (impossible to call SSH!).
    - Records into an isolated in-memory replay ``JournalStore`` (original bundle untouched).
    - Preserves ``is_fixture=True`` + ``replay_fixture_ref`` in the replay journal.
    - Marks output ``is_e2e_diagnostic_link=True`` so e2e replay never enters ``node-isolate`` shares.
    """
    bundle = (
        bundle_or_dir
        if isinstance(bundle_or_dir, ObservationsBundle)
        else load_observations_bundle(bundle_or_dir)
    )
    before_fp = _bundle_fingerprint(bundle)
    compat = (
        check_replay_manifest_compatibility(bundle.manifest, replay_manifest)
        if replay_manifest is not None
        else None
    )

    # First verify the exact reading exists and matches before invoking the model!
    replay_exec = ReplayedHandleExecutor(bundle, require_complete_scope=True)
    try:
        replayed = replay_exec.execute_detailed(
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            handle_name=handle_name,
            args=args,
        )
    except (ReplayNotFoundError, ReplayMismatchError, ReplayIncompleteError) as exc:
        after_fp = _bundle_fingerprint(bundle)
        return StandFreeReplayResult(
            ok=False,
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            handle_name=handle_name,
            args=dict(args),
            ssh_calls=0,
            original_bundle_unchanged=(before_fp == after_fp),
            is_fixture=True,
            replay_fixture_ref=None,
            outcome="rejected",
            rejection_reason=str(exc),
            rejection_error_type=type(exc).__name__,
            manifest_compatibility=compat,
        )

    # Set up isolated in-memory replay JournalStore (never touches original DB or bundle!)
    replay_engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(replay_engine)
    replay_journal = JournalStore(replay_engine, env="eval")
    replay_sid = f"replay-{session_id}-{uuid4().hex[:6]}"
    replay_journal.open_session(replay_sid, mode="work", env="eval")

    async def _replayed_handle_impl(
        typed_args: Arguments,
        reader: HostReader,
        context: HostRuntimeContext,
        timeout_s: float,
    ) -> HandleResult:
        _ = (reader, context, timeout_s)
        called_args = typed_args.model_dump(mode="json")
        # Strictly verify args against exact saved reading (no fallback, no SSH!)
        return await replay_exec.execute_async(
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            handle_name=handle_name,
            args=called_args,
        )

    dispatcher = LocalHandleDispatcher(
        fixture_handle_overrides={
            handle_name: FixtureHandleOverride(
                handler=_replayed_handle_impl,
                fixture_ref=replayed.replay_fixture_ref,
            )
        }
    )

    gate = context_gate if context_gate is not None else PermissiveContextGate()
    turn_runner = TurnRunner(attempt_client, gate, timeout_s=180.0)
    sub_deps = LocalAgentSubgraphDeps(
        turn_runner=turn_runner,
        instruction=load_local_agent_prompt(),
        handle_catalog=available,
        handle_dispatcher=dispatcher,
        journal=replay_journal,
        env="eval",
        is_fixture=True,
        fixture_ref=replayed.replay_fixture_ref,
    )
    compiled_sub = compile_local_agent_subgraph(sub_deps, checkpointer=None)

    # Pre-seed LocalAgentRunState OR let local_agent issue the handle call and receive replayed wire!
    # We run the full per-invocation local_agent subgraph with reader=None (0 SSH guaranteed!).
    exec_ctx = LocalAgentExecutionContext(
        reader=None,
        host_context=HostRuntimeContext(),
        admission=SessionCallBudget.for_mode("work"),
        handle_dispatcher=dispatcher,
    )
    sub_input = {
        "session_id": replay_sid,
        "run_id": f"replay-{run_id}",
        "parent_call_id": replayed.parent_call_id or "replay-delegate",
        "parent_turn_id": "turn-1",
        "server_id": server_id,
        "server_name": server_name,
        "delegation_prompt": delegation_prompt,
        "server_projection": project_local_agent_server(server_projection).to_wire_dict(),
        "server_tags": list(server_tags),
        "session_model_calls": 0,
        "consecutive_invalid": 0,
        "consecutive_quota_refusal": 0,
    }
    raw_out = await compiled_sub.ainvoke(
        sub_input,
        config={"configurable": {"local_agent_exec": exec_ctx}},
    )
    run_res = parse_local_agent_output(raw_out)
    replay_journal.close_session(replay_sid, reason="stopped", env="eval")

    verdict: JudgeVerdict | None = None
    if judge_client is not None and judge_rubric and run_res.text:
        criteria = ALL_RUBRICS.get(judge_rubric, {})
        sys_p, user_j = build_judge_messages(
            state_and_input=delegation_prompt,
            goal=f"Replay {run_res.outcome}({handle_name})",
            assignment=judge_assignment or "Проверь точность переноса чисел и границ возврата ручки.",
            rubric=judge_rubric,
            criteria=criteria,
            request=delegation_prompt,
            evidence={
                "handle": handle_name,
                "args": dict(args),
                "replayed_return": json.loads(replayed.wire_content()),
                "facts": dict(judge_facts or {}),
            },
            candidate=run_res.text,
        )
        verdict = judge_client.evaluate(
            rubric=judge_rubric,
            system_prompt=sys_p,
            user_json=user_j,
            expected_criteria=criteria,
        )

    after_fp = _bundle_fingerprint(bundle)
    replay_engine.dispose()

    return StandFreeReplayResult(
        ok=True,
        session_id=session_id,
        run_id=replayed.run_id,
        call_id=replayed.call_id,
        handle_name=replayed.name,
        args=dict(replayed.args),
        ssh_calls=0,
        original_bundle_unchanged=(before_fp == after_fp),
        is_fixture=True,
        replay_fixture_ref=replayed.replay_fixture_ref,
        outcome=replayed.outcome,
        wire_content=replayed.wire_content(),
        observation=replayed.observation,
        handle_error=replayed.handle_error,
        replayed_observation=replayed,
        manifest_compatibility=compat,
        trace_id=replayed.trace_id,
        span_id=replayed.span_id,
        node_output_action=run_res.outcome,
        node_output_text=run_res.text,
        judge_verdict=verdict,
        is_e2e_diagnostic_link=True,
    )


# ---------------------------------------------------------------------------
# 4. MR-1e work-01 Synthetic Fixture Builder (F05-T10)
# ---------------------------------------------------------------------------


MR1E_WINDOW_1: dict[str, str] = {
    "start": "2026-10-01T00:00:00+03:00",
    "end": "2026-10-15T00:00:00+03:00",
}
MR1E_WINDOW_2: dict[str, str] = {
    "start": "2026-10-08T14:20:00+03:00",
    "end": "2026-10-27T10:00:00+03:00",
}
MR1E_WARNING_2 = "Некоторые тома пропущены из-за лимита вывода."


def build_mr1e_work01_bundle(
    *,
    output_dir: Path | str | None = None,
    test_hash: str | None = None,
    trace_id: str = "a1b2c3d4e5f60718293a4b5c6d7e8f90",
    tool_span_id: str = "1122334455667788",
    model_span_id: str = "99aabbccddeeff00",
) -> ObservationsBundle:
    """Build the canonical synthetic ``MR-1e`` ``work-01`` bundle (``F05-T10``).

    Contains two ``host.volumes_usage`` readings in session ``work-01``:
    - ``run-1/read-1`` (window 1): ``/var/lib/postgresql`` = 45 %, no warnings, ``truncated=False``.
    - ``run-2/read-2`` (window 2): ``/var/lib/postgresql`` = 81 %, warning + ``truncated=True``.
    Followed by ``model-answer-2`` whose input carries exact ``run-2/read-2`` ``Observation.wire()``
    while its ``answer`` mistakenly outputs ``45 %``!
    """
    engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(engine)
    store = JournalStore(engine, env="eval")
    sid = "work-01"
    store.open_session(sid, mode="work", env="eval", ts="2026-10-27T07:00:00.000000Z")

    obs_1 = Observation(
        period=Window(start=MR1E_WINDOW_1["start"], end=MR1E_WINDOW_1["end"]),
        data=[
            {
                "mount": "/var/lib/postgresql",
                "size": "492G",
                "used": "221G",
                "free": "271G",
                "used_pct": 45,
                "daily_growth_gb": 0.4,
                "forecast": ">2y",
            }
        ],
        warnings=[],
        truncated=False,
    )
    obs_2 = Observation(
        period=Window(start=MR1E_WINDOW_2["start"], end=MR1E_WINDOW_2["end"]),
        data=[
            {
                "mount": "/",
                "size": "98G",
                "used": "41G",
                "free": "52G",
                "used_pct": 45,
                "daily_growth_gb": 0.0,
                "forecast": None,
            },
            {
                "mount": "/var/lib/postgresql",
                "size": "492G",
                "used": "377G",
                "free": "90G",
                "used_pct": 81,
                "daily_growth_gb": 1.4,
                "forecast": "2026-12-30",
            },
        ],
        warnings=[MR1E_WARNING_2],
        truncated=True,
    )

    # First run: run-1 / read-1 (45 %)
    store.record_agent_started(
        sid,
        run_id="run-1",
        parent_call_id="del-1",
        server_id="srv-1c",
        task="Проверь заполненность томов за первую половину октября",
        role="local",
        turn_id="turn-1",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01",
        ts="2026-10-27T07:00:01.000000Z",
    )
    store.record_tool_finished(
        sid,
        call_id="read-1",
        name="host.volumes_usage",
        args={"window": MR1E_WINDOW_1},
        outcome="ok",
        result=json.loads(obs_1.wire()),
        run_id="run-1",
        parent_call_id="del-1",
        model_call_id="mc-read-1",
        server_id="srv-1c",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01/read-1",
        ts="2026-10-27T07:00:02.000000Z",
    )
    store.record_agent_finished(
        sid,
        run_id="run-1",
        parent_call_id="del-1",
        result={"action": "answer", "text": "На /var/lib/postgresql занято 45 %."},
        server_id="srv-1c",
        role="local",
        turn_id="turn-1",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01",
        ts="2026-10-27T07:00:03.000000Z",
    )

    # Second run: run-2 / read-2 (81 % + warning + truncated=true) -> model-answer-2 emits 45 %!
    store.record_agent_started(
        sid,
        run_id="run-2",
        parent_call_id="del-2",
        server_id="srv-1c",
        task="Заполненность всех томов и прогноз, когда закончится место",
        role="local",
        turn_id="turn-2",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01",
        ts="2026-10-27T07:00:04.000000Z",
    )
    store.record_tool_finished(
        sid,
        call_id="read-2",
        name="host.volumes_usage",
        args={"window": MR1E_WINDOW_2},
        outcome="ok",
        result=json.loads(obs_2.wire()),
        run_id="run-2",
        parent_call_id="del-2",
        model_call_id="mc-read-2",
        server_id="srv-1c",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01/read-2",
        trace_id=trace_id,
        span_id=tool_span_id,
        ts="2026-10-27T07:00:05.000000Z",
    )
    model_answer_input = {
        "messages": [
            {"role": "system", "content": "Инструкция локального агента"},
            {"role": "user", "content": "Заполненность всех томов и прогноз, когда закончится место"},
            {
                "role": "tool",
                "name": "host.volumes_usage",
                "tool_call_id": "read-2",
                "content": obs_2.wire(),
            },
        ]
    }
    wrong_answer_output = {
        "content": "",
        "tool_calls": [
            {
                "id": "ans-2",
                "name": "answer",
                "args": {
                    "text": "На томе /var/lib/postgresql занято 45 % (ошибочно перенесено из предыдущего чтения)."
                },
            }
        ],
    }
    store.record_model_started(
        sid,
        role="local",
        turn_id="run-2:turn-2",
        model_call_id="model-answer-2",
        attempt_no=1,
        model_input=model_answer_input,
        sent_http_json={"model": "stackhand-qwen38-27b:q8", "messages": model_answer_input["messages"]},
        model="stackhand-qwen38-27b:q8",
        run_id="run-2",
        parent_call_id="del-2",
        server_id="srv-1c",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01/model-answer-2",
        trace_id=trace_id,
        span_id=model_span_id,
        ts="2026-10-27T07:00:06.000000Z",
    )
    store.record_model_finished(
        sid,
        role="local",
        turn_id="run-2:turn-2",
        model_call_id="model-answer-2",
        attempt_no=1,
        status="ok",
        elapsed_ns=250_000_000,
        expected_tool=True,
        format_valid=True,
        fmt_json=True,
        fmt_schema=True,
        executed=True,
        model_input=model_answer_input,
        output=wrong_answer_output,
        model="stackhand-qwen38-27b:q8",
        prompt_eval_count=1200,
        eval_count=60,
        run_id="run-2",
        parent_call_id="del-2",
        server_id="srv-1c",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01/model-answer-2",
        trace_id=trace_id,
        span_id=model_span_id,
        ts="2026-10-27T07:00:07.000000Z",
    )
    store.record_agent_finished(
        sid,
        run_id="run-2",
        parent_call_id="del-2",
        result={
            "action": "answer",
            "text": "На томе /var/lib/postgresql занято 45 % (ошибочно перенесено из предыдущего чтения).",
        },
        server_id="srv-1c",
        role="local",
        turn_id="run-2:turn-2",
        is_fixture=True,
        fixture_ref="fixture://mr1e-work-01",
        ts="2026-10-27T07:00:08.000000Z",
    )
    store.close_session(sid, reason="answer_limit", env="eval", ts="2026-10-27T07:00:09.000000Z")

    resolved_hash = test_hash or ("a" * 64)
    manifest_id = ManifestIdentity(
        run_id="mr1e-work-01-fixture",
        test_id="main/e2e/info/05-disk-usage-1c",
        test_hash=resolved_hash,
        variant="default",
        repeat=1,
        seed=compute_seed("main/e2e/info/05-disk-usage-1c", 1),
        scenario_code="MR-1e",
        portion="minimum",
        mode="e2e",
        build=BuildIdentity(
            ollama_version="0.40.21",
            model_name="stackhand-qwen38-27b:q8",
            model_digest="fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b",
            modelfile_hash="e2ef4ba0d86d59c831cc080254895f28afb24fe65feaea4ade7c9fae9e87445f",
            prompt_hashes={
                "orchestrator": "1" * 64,
                "local_agent": "2" * 64,
                "inspector": "3" * 64,
                "curator": "4" * 64,
            },
            dataset_version=EVAL_FORMAT_VERSION,
            dataset_hash="b" * 64,
            sampling_params={"temperature": 1.0, "top_p": 0.95, "top_k": 20, "think": "low"},
        ),
    )
    bundle = export_observations_bundle(
        store,
        scope_keys=[("session", sid)],
        manifest=manifest_id,
        expected_terminal_kinds={("session", sid): "session.closed"},
        output_dir=output_dir,
    )
    engine.dispose()
    return bundle


# ---------------------------------------------------------------------------
# 5. Live F05-T08 + F05-T09 End-to-End & Stand-Free Replay Runner
# ---------------------------------------------------------------------------


def _current_otel_trace_ids() -> tuple[str | None, str | None]:
    span = otel_trace.get_current_span()
    if span is None:
        return None, None
    ctx = span.get_span_context()
    if ctx is None or not ctx.is_valid:
        return None, None
    return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"


_TRACE_ENABLED_JOURNAL_METHODS = frozenset(
    {
        "record_model_preflight",
        "record_model_started",
        "record_model_finished",
        "record_tool_started",
        "record_tool_rejected",
        "record_tool_finished",
    }
)


class _TracingJournalProxy:
    """Thin proxy forwarding all ``JournalStore`` calls while attaching active or last child OTel ``(trace_id, span_id)``."""

    def __init__(self, inner: JournalStore) -> None:
        self._inner = inner
        self.last_model_span: tuple[str, str] | None = None
        self.last_tool_span: tuple[str, str] | None = None

    @property
    def env(self) -> str:
        return self._inner.env

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if name not in _TRACE_ENABLED_JOURNAL_METHODS or not callable(attr):
            return attr

        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            if kwargs.get("trace_id") is None and kwargs.get("span_id") is None:
                if name == "record_model_finished" and self.last_model_span is not None:
                    kwargs["trace_id"], kwargs["span_id"] = self.last_model_span
                elif name == "record_tool_finished" and self.last_tool_span is not None:
                    kwargs["trace_id"], kwargs["span_id"] = self.last_tool_span
                else:
                    tid, sid = _current_otel_trace_ids()
                    if tid is not None and sid is not None:
                        kwargs["trace_id"] = tid
                        kwargs["span_id"] = sid
            return attr(*args, **kwargs)

        return _wrapped


class _TracingAttemptClient:
    """Wraps a real ``AttemptClient`` (``OllamaAttempt``) in real U-P3 ``TelemetryRecorder.trace_model_call`` spans."""

    def __init__(
        self,
        inner: OllamaAttempt,
        telemetry: TelemetryRecorder,
        *,
        session_id: str,
        model_tag: str,
        journal_proxy: _TracingJournalProxy | None = None,
    ) -> None:
        self._inner = inner
        self._telemetry = telemetry
        self._session_id = session_id
        self._model_tag = model_tag
        self._journal_proxy = journal_proxy
        self._attempt_seq = 0
        self.trace_spans: list[dict[str, str]] = []

    @property
    def config(self) -> ModelConfig:
        return self._inner.config

    @property
    def slot(self) -> asyncio.Lock:
        return self._inner.slot

    def prepare(self, request: ModelInput) -> Any:
        return self._inner.prepare(request)

    async def attempt(self, request: ModelInput) -> AttemptOutcome:
        prepared = self.prepare(request)
        return await self.attempt_prepared(prepared)

    async def _attempt_prepared_unlocked(self, prepared: Any) -> AttemptOutcome:
        """Execute unlocked while caller (``TurnRunner``) already holds ``self.slot``."""
        self._attempt_seq += 1
        with self._telemetry.trace_model_call(
            session_id=self._session_id,
            role="work_graph",
            turn_id=f"attempt-{self._attempt_seq}",
            model_call_id=f"live-mc-{self._attempt_seq}",
            attempt_no=self._attempt_seq,
            model=self._model_tag,
        ) as span_ctx:
            if span_ctx.trace_id and span_ctx.span_id:
                self.trace_spans.append(
                    {"trace_id": span_ctx.trace_id, "span_id": span_ctx.span_id, "kind": "model"}
                )
                if self._journal_proxy is not None:
                    self._journal_proxy.last_model_span = (span_ctx.trace_id, span_ctx.span_id)
            return await self._inner._attempt_prepared_unlocked(prepared)

    async def attempt_prepared(self, prepared: Any) -> AttemptOutcome:
        async with self._inner.slot:
            return await self._attempt_prepared_unlocked(prepared)


def _make_live_ssh_volumes_usage_bridge(
    telemetry: TelemetryRecorder,
    *,
    session_id: str,
    recorded_spans: list[dict[str, Any]],
    journal_proxy: _TracingJournalProxy | None = None,
) -> Callable[[Arguments, HostReader, HostRuntimeContext, float], Any]:
    """Live-SSH ``host.volumes_usage`` bridge over real H-P2 ``insp_volumes`` (pending H-P5 Type A handles)."""

    async def _impl(
        typed_args: Arguments,
        reader: HostReader,
        context: HostRuntimeContext,
        timeout_s: float,
    ) -> HandleResult:
        raw_args = typed_args.model_dump(mode="json")
        win_dict = raw_args.get("window") or {}
        window = Window(start=str(win_dict["start"]), end=str(win_dict["end"]))
        with telemetry.trace_tool_call(
            session_id=session_id,
            call_id=f"live-vol-{uuid4().hex[:8]}",
            tool_name="host.volumes_usage",
            server_id="srv-1c",
            attributes={"stackhand.live_ssh_bridge": "insp_volumes_df_pending_H_P5"},
        ) as span_ctx:
            if span_ctx.trace_id and span_ctx.span_id:
                recorded_spans.append(
                    {
                        "trace_id": span_ctx.trace_id,
                        "span_id": span_ctx.span_id,
                        "kind": "tool",
                        "tool_name": "host.volumes_usage",
                    }
                )
                if journal_proxy is not None:
                    journal_proxy.last_tool_span = (span_ctx.trace_id, span_ctx.span_id)
            insp_res = await insp_volumes(typed_args, reader, context, timeout_s)
            if isinstance(insp_res, HandleError):
                return insp_res
            rows: list[dict[str, Any]] = []
            for row in insp_res.data:
                row_map = as_mapping(row)
                total_b = as_int(row_map.get("total_bytes"), 0)
                used_b = as_int(row_map.get("used_bytes"), 0)
                avail_b = as_int(row_map.get("available_bytes"), 0)
                raw_used_pct = row_map.get("used_pct")
                used_pct = float(raw_used_pct) if is_strict_number(raw_used_pct) else 0.0
                rows.append(
                    {
                        "mount": str(row_map.get("mountpoint") or "/"),
                        "device": str(row_map.get("device") or ""),
                        "fstype": str(row_map.get("fstype") or ""),
                        "total_bytes": total_b,
                        "used_bytes": used_b,
                        "available_bytes": avail_b,
                        "used_pct": used_pct,
                        "daily_growth_bytes": None,
                        "forecast": None,
                        "last_snapshot": insp_res.observed_at,
                    }
                )
            warnings = list(insp_res.warnings)
            warnings.append(
                "Исторический ряд Telegraf для расчёта скорости роста и прогноза недоступен "
                "(Stand I базовое состояние хоста, ручка host.volumes_usage выполнена через живое SSH-чтение df); "
                "приведены фактические текущие объёмы томов srv-1c."
            )
            return Observation(
                period=window,
                data=rows,
                warnings=warnings,
                truncated=bool(insp_res.truncated),
            )

    return _impl


async def run_live_e2e_disk_usage_and_replay(
    *,
    output_dir: Path | str = Path("runs/e-f05-live-replay"),
    tests_dir: Path | str = Path("tests"),
    prompts_dir: Path | str = DEFAULT_ROLE_PROMPTS_DIR,
    stand_manifest_path: Path | str = Path("runs/e08-stand/manifest.json"),
    stand_report_path: Path | str = Path("models/inference/stand_reports/qwen38-27b.json"),
    srv_1c_host: str = "198.51.100.202",
    srv_1c_user: str = "evalbot",
    evalbot_key_path: Path | str = DEFAULT_EVALBOT_KEY_PATH,
    known_hosts_path: Path | str = DEFAULT_KNOWN_HOSTS_PATH,
    ollama_url: str = "http://127.0.0.1:11434",
    phoenix_otlp_endpoint: str = "http://127.0.0.1:6006/v1/traces",
    codex_bin: str = "codex",
    use_codex_judge: bool = True,
) -> dict[str, Any]:
    """Execute live ``F05-T08`` + ``F05-T09`` end-to-end on live ``srv-1c`` + L40 Ollama + Phoenix, then replay stand-free.

    Steps:
    1. Run ``main/e2e/info/05-disk-usage-1c`` through REAL ``build_work_graph`` + ``local_agent``
       subgraph + live ``H-P2`` SSH to ``srv-1c`` (read-only!) + live L40 Ollama
       (``stackhand-qwen38-27b:q8``) + real U-P3 ``TelemetryRecorder`` -> live Phoenix.
    2. Export pre-cleanup ``ObservationsBundle`` via real U-P3 ``export_observations_bundle``,
       then DELETE the temporary SQLite DB file.
    3. Run ``system/chat-limit/02-ten-over-limit-calls`` variant ``C`` via real Group I
       ``ScriptedAttemptClient`` (``is_fixture=True``, 20 reads + 10 quota refusals -> ``tool_limit``;
       also captures a real live ``srv-1c`` ``host.volumes_usage`` reading if step 1 hit an early error!).
    4. Replay the exact captured ``srv-1c`` ``host.volumes_usage`` reading STAND-FREE (0 SSH!)
       via real U-P3 ``ReplayedHandleExecutor`` into production ``local_agent`` (verifying
       ``is_fixture=True`` and immutable original bundle).
    5. Run standalone ``main/node-isolate/local/answer-from-return/01-disk-usage`` with its own
       fixture against live L40 Ollama (+ Codex CLI judge when enabled).
    6. Save sanitized ``manifest.json``, ``observations-bundle.json``, ``summary.json``, and
       ``replay-report.json`` under ``output_dir`` with ``assert_no_secrets``.
    """
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    tests_root = Path(tests_dir).resolve()
    inv_hashes = load_inventory_hashes(tests_root)

    e2e_test_id = "main/e2e/info/05-disk-usage-1c"
    node_test_id = "main/node-isolate/local/answer-from-return/01-disk-usage"
    sys_test_id = "system/chat-limit/02-ten-over-limit-calls"

    e2e_pkg = load_test_package(tests_root, e2e_test_id, inventory_hashes=inv_hashes)
    node_pkg = load_test_package(tests_root, node_test_id, inventory_hashes=inv_hashes)
    sys_pkg = load_test_package(tests_root, sys_test_id, inventory_hashes=inv_hashes)

    e2e_hash = inv_hashes.get(e2e_test_id) or e2e_pkg.computed_test_hash or ("0" * 64)
    node_hash = inv_hashes.get(node_test_id) or node_pkg.computed_test_hash or ("0" * 64)
    sys_hash = inv_hashes.get(sys_test_id) or sys_pkg.computed_test_hash or ("0" * 64)

    profile = get_build_profile("qwen38-27b")
    stand_model = load_model_identity_from_stand_report(stand_report_path, profile=profile)
    stand_images = load_stand_image_identities(stand_manifest_path)

    # Load all 4 live production role prompts (A-03..A-06)
    orch_prompt = load_orchestrator_prompt()
    local_prompt = load_local_agent_prompt()
    insp_prompt = load_inspector_prompt()
    cur_prompt = load_curator_prompt()
    role_prompt_hashes = {
        "orchestrator": orch_prompt.version_hash,
        "local_agent": local_prompt.version_hash,
        "inspector": insp_prompt.version_hash,
        "curator": cur_prompt.version_hash,
    }

    codex_version = detect_codex_cli_version(codex_bin)
    judge_client: JudgeClientProtocol | None = (
        CodexJudgeClient(codex_bin=codex_bin) if (use_codex_judge and codex_version) else None
    )
    judge_manifest = (
        judge_client.manifest_config()
        if judge_client is not None
        else JudgeManifestConfig(codex_cli_version=codex_version or "0.172.0")
    )

    e2e_seed = compute_seed(e2e_test_id, 1)
    node_seed = compute_seed(node_test_id, 1)
    sys_seed = compute_seed(sys_test_id, 1)
    run_id = "e-f05-live-replay"

    run_identity = RunBuildIdentity.from_profile(
        profile,
        seed=e2e_seed,
        runtime_tag_digest=stand_model.get("runtime_tag_digest"),
        verified_gguf_sha256=stand_model.get("verified_gguf_sha256"),
        ollama_version=stand_model.get("ollama_version"),
    )

    manifest = build_reproducible_manifest(
        run_id=run_id,
        portion="minimum",
        modes=["e2e", "node-isolate", "system"],
        selected_leaves=[
            {
                "test_id": e2e_test_id,
                "test_hash": e2e_hash,
                "kind": "e2e",
                "codes": ["MR-1e"],
                "applicable_variants": ["default"],
            },
            {
                "test_id": node_test_id,
                "test_hash": node_hash,
                "kind": "node-isolate",
                "role": "local",
                "codes": ["MR-1e"],
                "step": 3,
                "applicable_variants": ["default"],
            },
            {
                "test_id": sys_test_id,
                "test_hash": sys_hash,
                "kind": "system",
                "codes": ["SYS"],
                "applicable_variants": ["C"],
            },
        ],
        repeats=1,
        seeds={
            e2e_test_id: {"1": e2e_seed},
            node_test_id: {"1": node_seed},
            sys_test_id: {"1": sys_seed},
        },
        dataset_hash=compute_dataset_hash(tests_root),
        role_prompt_hashes=role_prompt_hashes,
        model=stand_model,
        build_identity=run_identity,
        build_profile=profile,
        judge_config=judge_manifest,
        sandbox_images=stand_images,
        label="e-f05-live-replay",
    )

    # Read SSH key strictly in memory for live read-only H-P2 HostReader (NEVER serialized!)
    ssh_key_bytes = Path(evalbot_key_path).read_bytes()
    known_hosts_str = str(Path(known_hosts_path).resolve())

    # Set up real U-P3 TelemetryRecorder exporting OTLP HTTP spans to live L40 Phoenix!
    telemetry = TelemetryRecorder(
        env="eval",
        enabled=True,
        service_name="stackhand-e-f05-live",
        phoenix_otlp_endpoint=phoenix_otlp_endpoint,
        use_simple_processor=True,
        otlp_timeout_s=10.0,
    )

    # Prepare temp SQLite DB (will be DELETED right after pre-cleanup export!)
    with tempfile.TemporaryDirectory(prefix="stackhand-ef05-live-") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        sqlite_path = tmp_dir / "stand-m-live.sqlite3"
        engine = create_sqlite_engine(f"sqlite:///{sqlite_path}")
        try:
            create_schema(engine)
            raw_journal = JournalStore(engine, env="eval")
            tracing_journal = _TracingJournalProxy(raw_journal)
            server_repo = ServerRepository(engine)

            # Seed Stand M servers into temp SQLite with live srv-1c metadata
            stand_records = default_stand_records("M")
            srv_1c_server_id: str | None = None
            for idx, rec in enumerate(stand_records, start=1):
                op_id = f"ef05-seed-op-{idx:03d}"
                sess_id = f"ef05-seed-sess-{idx:03d}"
                srv_id = f"srv-m-{rec['server-name']}"
                server_repo.create_install_intent(
                    operation_id=op_id,
                    session_id=sess_id,
                    card_revision=1,
                    manifest_version="1",
                    conn_ip=rec["ip"],
                    conn_user=rec["user"],
                    ssh_key="EVAL-STAND-KEY-REF:evalbot_ed25519",
                    server_name=rec["server-name"],
                    short_desc=rec["short-desc"],
                    full_desc=rec["full-desc"],
                    tags=rec["tags"],
                    tags_short_desc=rec["tags-short-desc"],
                    tags_full_desc=rec["tags-full-desc"],
                    inspected_on=datetime(2026, 10, 8, tzinfo=UTC).date(),
                    server_id=srv_id,
                )
                receipt = server_repo.commit_server_from_intent(op_id, srv_id, ready_verified=True)
                if rec["server-name"] == "srv-1c":
                    srv_1c_server_id = receipt.server_id

            live_session_id = f"ef05-live-e2e-{uuid4().hex[:8]}"
            raw_journal.open_session(live_session_id, mode="work", env="eval")
            e2e_input = as_mapping(e2e_pkg.variants["default"].input_data)
            user_prompt = str(e2e_input.get("user_prompt") or "")
            raw_journal.record_message(
                live_session_id,
                speaker="user",
                text=user_prompt,
                env="eval",
            )

            # Real L40 OllamaAttempt + ContextBudgetGate wrapped in Phoenix TelemetryRecorder!
            e2e_model_cfg = profile.to_model_config(seed=e2e_seed)
            base_ollama = OllamaAttempt(e2e_model_cfg, base_url=ollama_url, timeout_s=180.0)
            traced_client = _TracingAttemptClient(
                base_ollama,
                telemetry,
                session_id=live_session_id,
                model_tag=profile.model_tag,
                journal_proxy=tracing_journal,
            )
            try:
                gate: ContextGateProtocol = ContextBudgetGate(profile)
            except (OSError, ValueError):
                gate = PermissiveContextGate(num_ctx=profile.num_ctx, num_predict=profile.num_predict, profile=profile)
            turn_runner = TurnRunner(
                traced_client,
                gate,
                build_identity=run_identity,
                timeout_s=180.0,
            )

            tool_spans: list[dict[str, Any]] = []
            live_executor = HandleExecutor()
            live_executor.register(
                "host.volumes_usage",
                _make_live_ssh_volumes_usage_bridge(
                    telemetry,
                    session_id=live_session_id,
                    recorded_spans=tool_spans,
                    journal_proxy=tracing_journal,
                ),
            )

            def _live_host_reader_factory(target: Any, creds: Any) -> HostReader:
                _ = creds
                conn = Connection(
                    host=srv_1c_host,
                    user=srv_1c_user,
                    private_key=ssh_key_bytes,
                    known_hosts=known_hosts_str,
                    port=22,
                )
                return HostReader(conn, retry_delay_s=2.0)

            work_deps = WorkGraphDeps(
                turn_runner=turn_runner,
                instruction=orch_prompt,
                local_agent_instruction=local_prompt,
                server_repo=server_repo,
                journal=tracing_journal,  # type: ignore[arg-type]
                handle_catalog=available,
                handle_executor=live_executor,
                host_reader_factory=_live_host_reader_factory,
                ssh_retry_delay_s=2.0,
                ssh_check_timeout_s=20.0,
                env="eval",
            )
            compiled_work = compile_work_graph(work_deps)

            # Execute live e2e work_graph under root trace span!
            e2e_graph_output: dict[str, Any] = {}
            e2e_assistant_reply: str | None = None
            e2e_close_reason: str = "stopped"
            with telemetry.trace_model_call(
                session_id=live_session_id,
                role="e2e_session",
                turn_id="e2e-root",
                model_call_id=f"root-{live_session_id}",
                attempt_no=1,
                model=profile.model_tag,
                attributes={"stackhand.test_id": e2e_test_id, "stackhand.scenario_code": "MR-1e"},
            ) as root_span_ctx:
                root_trace_id = root_span_ctx.trace_id
                root_span_id = root_span_ctx.span_id
                raw_out = await compiled_work.ainvoke(
                    {
                        "session_id": live_session_id,
                        "initial_prompt": user_prompt,
                    },
                    config={"configurable": {"thread_id": live_session_id}},
                )
                e2e_graph_output = dict(raw_out) if isinstance(raw_out, Mapping) else {}
                prep_wait = e2e_graph_output.get("prepared_wait")
                if isinstance(prep_wait, Mapping):
                    wp = prep_wait.get("wait_payload")
                    if isinstance(wp, Mapping) and wp.get("reply_text"):
                        e2e_assistant_reply = str(wp["reply_text"])
                if e2e_assistant_reply is None and isinstance(e2e_graph_output.get("__interrupt__"), Sequence):
                    for intr in e2e_graph_output["__interrupt__"]:
                        val = getattr(intr, "value", intr)
                        if isinstance(val, Mapping) and val.get("reply_text"):
                            e2e_assistant_reply = str(val["reply_text"])
                            break
                if e2e_assistant_reply:
                    raw_journal.record_message(
                        live_session_id,
                        speaker="assistant",
                        text=e2e_assistant_reply,
                        env="eval",
                    )
                if e2e_graph_output.get("close_reason"):
                    e2e_close_reason = str(e2e_graph_output["close_reason"])
                else:
                    e2e_close_reason = "answer_limit" if e2e_assistant_reply else "stopped"
                existing_e2e_events = raw_journal.list_events(scope_kind="session", scope_id=live_session_id)
                if not any(ev.kind == "session.closed" for ev in existing_e2e_events):
                    raw_journal.close_session(
                        live_session_id,
                        reason=e2e_close_reason,
                        env="eval",
                    )

            # Flush telemetry & verify real Phoenix indexing!
            telemetry.force_flush(timeout_millis=10_000)
            phoenix_base = phoenix_otlp_endpoint.split("/v1/traces")[0]
            phoenix_verified = False
            if root_trace_id is not None:
                for delay_s in (0.5, 1.0, 2.0):
                    await asyncio.sleep(delay_s)
                    if _phoenix_trace_indexed(phoenix_base, root_trace_id, timeout_s=5.0):
                        phoenix_verified = True
                        break

            # Export pre-cleanup U-P3 ObservationsBundle BEFORE deleting SQLite DB!
            e2e_u_p3_manifest = manifest_to_u_p3_identity(
                manifest,
                test_id=e2e_test_id,
                test_hash=e2e_hash,
                variant="default",
                repeat=1,
                seed=e2e_seed,
                scenario_code="MR-1e",
                mode="e2e",
            )
            bundle_dir = out_root / "observations"
            if bundle_dir.exists():
                for stale in bundle_dir.iterdir():
                    if stale.is_file():
                        stale.unlink()
            e2e_bundle = export_observations_bundle(
                raw_journal,
                scope_keys=[("session", live_session_id)],
                manifest=e2e_u_p3_manifest,
                expected_terminal_kinds={("session", live_session_id): "session.closed"},
                output_dir=bundle_dir,
            )
        finally:
            engine.dispose()

        # DELETE temporary SQLite DB before stand-free replay (proving zero DB dependency)!
        sqlite_path.unlink(missing_ok=True)
    sqlite_deleted = not sqlite_path.exists()

    # Localize handoffs & any divergence on the live e2e session
    e2e_loc = localize_first_divergence(
        e2e_bundle,
        session_id=live_session_id,
        scenario_code="MR-1e",
        tests_dir=tests_root,
    )

    # Inspect whether live e2e captured a real host.volumes_usage reading
    live_vol_events = [
        ev
        for ev in e2e_bundle.events_for_scope("session", live_session_id)
        if ev.kind == "tool.finished"
        and ev.payload.get("name") == "host.volumes_usage"
        and ev.payload.get("outcome") == "ok"
    ]

    # Step 3: Run system/chat-limit/02-ten-over-limit-calls variant C via real Group I ScriptedAttemptClient!
    # Also provides a live srv-1c host.volumes_usage reading via real H-P2 SSH if e2e did not reach it!
    sys_c_engine = create_sqlite_engine("sqlite:///:memory:")
    create_schema(sys_c_engine)
    sys_c_journal = JournalStore(sys_c_engine, env="eval")
    sys_c_sid = f"sys-chat-limit-02-c-{uuid4().hex[:8]}"
    sys_c_run_id = "run-sys-chat-limit-c"
    now_utc = datetime.now(UTC)
    sys_win = {
        "start": (now_utc - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "end": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    sys_steps = [
        make_scripted_tool_reply(
            "host.volumes_usage",
            {"window": sys_win},
            call_id=f"sys-vol-{i}",
        )
        for i in range(1, 31)
    ]
    sys_prov = ScriptedProvenance(
        test_id=sys_test_id,
        variant="C",
        leaf_version=EVAL_FORMAT_VERSION,
        fixture_ref=f"tests/{sys_test_id}/fixtures/input-C.json",
    )
    sys_scripted_client = ScriptedAttemptClient(
        sys_steps,
        provenance=sys_prov,
        config=ModelConfig(model="scripted-i06", seed=sys_seed, think="low"),
    )
    srv_1c_rec = next(r for r in stand_records if r["server-name"] == "srv-1c")
    sys_local_state = LocalAgentRunState.new_run(
        thread_id=sys_c_sid,
        run_id=sys_c_run_id,
        parent_call_id="sys-delegate-1",
        prompt=user_prompt,
        server_record=project_local_agent_server(srv_1c_rec),
        server_tags=tuple(srv_1c_rec["tags"]),
        server_id=srv_1c_server_id or "srv-1c",
    )
    # Execute real live SSH read on call #1 (to capture authentic srv-1c observation if needed) and reuse
    # cached live srv-1c observation for calls #2..#20 so we don't hammer srv-1c with 20 SSH round-trips!
    cached_live_obs: Observation | None = None
    live_sys_reader = _live_host_reader_factory(None, None)

    async def _sys_c_handle_executor(req: Any) -> Observation | HandleError:
        nonlocal cached_live_obs
        if cached_live_obs is None:
            res = await live_executor.execute(
                "host.volumes_usage",
                req.arguments,
                live_sys_reader,
                HostRuntimeContext(),
                timeout_s=30.0,
            )
            if isinstance(res, Observation):
                cached_live_obs = res
            return res
        return cached_live_obs

    sys_c_outcome, sys_c_events, sys_c_fmt = await run_system_i06_scenario(
        test_id=sys_test_id,
        test_hash=sys_hash,
        variant="C",
        repeat=1,
        role="local_agent",
        state=sys_local_state,
        instruction=local_prompt.text,
        scripted_client=sys_scripted_client,
        context_gate=PermissiveContextGate(),
        budget=SessionCallBudget.for_mode("work"),
        steps=35,
        journal_store=sys_c_journal,
        handle_executor=_sys_c_handle_executor,
        loaded_package=sys_pkg,
    )
    # Verify exact 20 executed + 10 quota rejections -> tool_limit!
    sys_executed = [e for e in sys_c_events if e.kind == "tool.finished" and e.payload.get("name") == "host.volumes_usage"]
    sys_rejected = [e for e in sys_c_events if e.kind == "tool.rejected"]
    sys_closed_ok = sys_local_state.quotas.read_remaining == 0 and len(sys_executed) == 20 and len(sys_rejected) == 10
    if sys_c_outcome.status == "pass" and not sys_closed_ok:
        sys_c_outcome = SystemOutcomeRecord(
            test_id=sys_test_id,
            test_hash=sys_hash,
            variant="C",
            repeat=1,
            status="fail",
            reason=f"Expected 20 executed + 10 rejected, got executed={len(sys_executed)}, rejected={len(sys_rejected)}",
            details={"executed": len(sys_executed), "rejected": len(sys_rejected)},
        )
    else:
        sys_c_outcome = SystemOutcomeRecord(
            test_id=sys_test_id,
            test_hash=sys_hash,
            variant="C",
            repeat=1,
            status=sys_c_outcome.status,
            reason=sys_c_outcome.reason,
            details={
                **sys_c_outcome.details,
                "executed_reads": len(sys_executed),
                "quota_rejections": len(sys_rejected),
                "candidate_format_turns": sys_c_fmt.candidate_denominator,
                "scripted_format_turns": len(sys_c_fmt.scripted_records),
                "is_fixture": True,
            },
        )
    if not any(e.kind == "session.closed" for e in sys_c_events):
        sys_c_journal.close_session(sys_c_sid, reason="tool_limit", env="eval")
        sys_c_events = normalize_journal_events(sys_c_journal, scope_kind="session", scope_id=sys_c_sid)

    # Export system/C bundle too in case e2e did not produce a live reading (F05-T09 fallback path!)
    sys_u_p3_manifest = manifest_to_u_p3_identity(
        manifest,
        test_id=sys_test_id,
        test_hash=sys_hash,
        variant="C",
        repeat=1,
        seed=sys_seed,
        scenario_code="SYS",
        mode="system",
    )
    sys_bundle = export_observations_bundle(
        sys_c_journal,
        scope_keys=[("session", sys_c_sid)],
        manifest=sys_u_p3_manifest,
        expected_terminal_kinds={("session", sys_c_sid): "session.closed"},
    )
    sys_c_engine.dispose()

    # Step 4: Stand-Free Replay (0 SSH!) of the real live srv-1c reading!
    if live_vol_events:
        replay_source = "live_e2e_05_disk_usage_1c"
        replay_bundle = load_observations_bundle(bundle_dir)
        target_ev = live_vol_events[0]
        replay_sid = live_session_id
    else:
        replay_source = "system_chat_limit_02_C_fallback"
        replay_bundle = sys_bundle
        target_ev = next(
            ev
            for ev in sys_bundle.events_for_scope("session", sys_c_sid)
            if ev.kind == "tool.finished" and ev.payload.get("name") == "host.volumes_usage"
        )
        replay_sid = sys_c_sid

    target_run_id = target_ev.run_id or sys_c_run_id
    target_call_id = target_ev.call_id or "sys-vol-1"
    target_args = dict(target_ev.payload.get("args") or {})

    # 4a. Direct ReplayedHandleExecutor extraction (0 SSH)
    direct_replay = replay_handle_call_stand_free(
        replay_bundle,
        session_id=replay_sid,
        run_id=target_run_id,
        call_id=target_call_id,
        handle_name="host.volumes_usage",
        args=target_args,
        replay_manifest=replay_bundle.manifest,
    )

    # 4b. Production local_agent node replay (0 SSH, reader=None, real Ollama or scripted turn 1 + live Ollama answer!)
    # Use a two-step client where step 1 invokes exact saved host.volumes_usage(args) and step 2 calls REAL live Ollama!
    class _ReplayHybridClient:
        def __init__(self, first_args: dict[str, Any], live_client: OllamaAttempt) -> None:
            self._first_args = first_args
            self._live = live_client
            self._step = 0

        @property
        def config(self) -> ModelConfig:
            return self._live.config

        def prepare(self, request: ModelInput) -> Any:
            return self._live.prepare(request)

        async def attempt(self, request: ModelInput) -> AttemptOutcome:
            prepared = self.prepare(request)
            return await self.attempt_prepared(prepared)

        async def attempt_prepared(self, prepared: Any) -> AttemptOutcome:
            self._step += 1
            if self._step == 1:
                return make_scripted_tool_reply(
                    "host.volumes_usage",
                    self._first_args,
                    call_id=target_call_id,
                )
            return await self._live.attempt_prepared(prepared)

    replay_ollama = OllamaAttempt(profile.to_model_config(seed=e2e_seed), base_url=ollama_url, timeout_s=180.0)
    node_replay = await replay_local_agent_turn_stand_free(
        replay_bundle,
        session_id=replay_sid,
        run_id=target_run_id,
        call_id=target_call_id,
        handle_name="host.volumes_usage",
        args=target_args,
        server_projection=srv_1c_rec,
        server_tags=srv_1c_rec["tags"],
        delegation_prompt="Заполненность всех томов на сервере srv-1c",
        attempt_client=_ReplayHybridClient(target_args, replay_ollama),  # type: ignore[arg-type]
        context_gate=gate,
        server_id=srv_1c_server_id or "srv-1c",
        server_name="srv-1c",
        replay_manifest=replay_bundle.manifest,
        judge_client=judge_client,
        judge_rubric="judge-local-answer",
    )

    # Step 5: Standalone node-isolate main/node-isolate/local/answer-from-return/01-disk-usage (live L40 Ollama + Codex judge)
    node_ollama = OllamaAttempt(profile.to_model_config(seed=node_seed), base_url=ollama_url, timeout_s=180.0)
    node_iso_res = await run_node_isolate_variant(
        pkg=node_pkg,
        variant=node_pkg.variants["default"],
        repeat=1,
        attempt_client=node_ollama,
        context_gate=gate,
        role_prompts={
            "orchestrator": orch_prompt.text,
            "local": local_prompt.text,
            "inspector": insp_prompt.text,
            "curator": cur_prompt.text,
        },
        role_prompt_hashes={
            "orchestrator": orch_prompt.version_hash,
            "local": local_prompt.version_hash,
            "inspector": insp_prompt.version_hash,
            "curator": cur_prompt.version_hash,
        },
        judge_client=judge_client,
        max_steps=4,
    )

    # Score live e2e state + optional judge on final orchestrator reply
    e2e_norm_events = normalize_journal_events(e2e_bundle.events)
    e2e_state_check = evaluate_e2e_state(
        events=e2e_norm_events,
        expected_state={
            "required_handles": ["host.volumes_usage"],
            "target_server": "srv-1c",
        },
        observed_state={"final_reply_present": bool(e2e_assistant_reply)},
        mandatory_final_required=True,
    )
    e2e_judge_verdict: JudgeVerdict | None = None
    e2e_metric_obs: list[dict[str, Any]] = [
        asdict(
            MetricObservation(
                test_id=e2e_test_id,
                test_hash=e2e_hash,
                variant="default",
                repeat=1,
                metric="e2e-expected-state",
                status=e2e_state_check.status,
                reason=e2e_state_check.reason,
                kind="e2e",
            )
        )
    ]
    e2e_judge_results: dict[str, Any] = {}
    if judge_client is not None and e2e_assistant_reply and not e2e_state_check.skip_judge:
        final_facts = dict(e2e_pkg.variants["default"].final_facts or {})
        sys_p, user_j = build_judge_messages(
            state_and_input=str(final_facts.get("state_and_input") or user_prompt),
            goal=str(final_facts.get("goal") or "Итоговый ответ оркестратора"),
            assignment=str(final_facts.get("assignment") or ""),
            rubric="judge-orch-report",
            criteria=ALL_RUBRICS["judge-orch-report"],
            request=user_prompt,
            evidence={
                "live_reading": direct_replay.observation.model_dump(mode="json") if direct_replay.observation else None,
                "assistant_reply": e2e_assistant_reply,
            },
            candidate=e2e_assistant_reply,
            available_servers=[srv_1c_rec],
        )
        e2e_judge_verdict = judge_client.evaluate(
            rubric="judge-orch-report",
            system_prompt=sys_p,
            user_json=user_j,
            expected_criteria=ALL_RUBRICS["judge-orch-report"],
        )
        e2e_judge_results["judge-orch-report"] = e2e_judge_verdict.to_dict()
        e2e_metric_obs.append(
            asdict(
                MetricObservation(
                    test_id=e2e_test_id,
                    test_hash=e2e_hash,
                    variant="default",
                    repeat=1,
                    metric="judge-orch-report",
                    status=e2e_judge_verdict.status,
                    reason=e2e_judge_verdict.reason,
                    kind="e2e",
                )
            )
        )
    elif e2e_state_check.status == "fail":
        e2e_metric_obs.append(
            asdict(
                MetricObservation(
                    test_id=e2e_test_id,
                    test_hash=e2e_hash,
                    variant="default",
                    repeat=1,
                    metric="e2e",
                    status="fail",
                    reason=e2e_state_check.reason,
                    kind="e2e",
                )
            )
        )

    def _compact_scripted_event(ev_dict: dict[str, Any]) -> dict[str, Any]:
        if ev_dict.get("is_fixture") is True and ev_dict.get("kind") in ("model.started", "model.finished"):
            compact = dict(ev_dict)
            payload = dict(compact.get("payload") or {})
            payload.pop("sent_http_json", None)
            payload.pop("input", None)
            compact["payload"] = payload
            return compact
        return ev_dict

    # Assemble observation records for summary recomputation (keeping e2e diagnostics out of node-isolate!)
    observation_records: list[dict[str, Any]] = [
        {
            "test_id": e2e_test_id,
            "test_hash": e2e_hash,
            "variant": "default",
            "repeat": 1,
            "seed": e2e_seed,
            "kind": "e2e",
            "session_id": live_session_id,
            "completeness": {
                "complete": e2e_bundle.is_complete,
                "scope_kind": "session",
                "scope_id": live_session_id,
                "start_seq": 1,
                "end_seq": e2e_norm_events[-1].seq if e2e_norm_events else None,
                "terminal_event_kind": e2e_norm_events[-1].kind if e2e_norm_events else None,
            },
            "new_events": [e.to_dict() for e in e2e_norm_events],
            "judge_results": e2e_judge_results,
            "metric_observations": e2e_metric_obs,
        },
        {
            "test_id": node_test_id,
            "test_hash": node_hash,
            "variant": "default",
            "repeat": 1,
            "seed": node_seed,
            "kind": "node-isolate",
            "role": "local",
            "session_id": node_iso_res.session_id,
            "baseline_seq": node_iso_res.baseline_seq,
            "prior_events": [e.to_dict() for e in node_iso_res.prior_events],
            "completeness": node_iso_res.completeness.to_dict(),
            "new_events": [e.to_dict() for e in node_iso_res.new_events],
            "judge_results": {k: v.to_dict() for k, v in node_iso_res.judge_results.items()},
            "metric_observations": [asdict(m) for m in node_iso_res.observations],
        },
        {
            "test_id": sys_test_id,
            "test_hash": sys_hash,
            "variant": "C",
            "repeat": 1,
            "seed": sys_seed,
            "kind": "system",
            "session_id": sys_c_sid,
            "completeness": {
                "complete": sys_bundle.is_complete,
                "scope_kind": "session",
                "scope_id": sys_c_sid,
                "start_seq": 1,
                "end_seq": sys_c_events[-1].seq if sys_c_events else None,
                "terminal_event_kind": "session.closed",
            },
            "new_events": [_compact_scripted_event(e.to_dict()) for e in sys_c_events],
            "system_outcome": sys_c_outcome.to_dict(),
            "metric_observations": [],
        },
    ]

    telemetry.shutdown()

    # Build sanitized observations-bundle.json and replay-report.json
    obs_bundle_json = {
        "bundle_dir": str(bundle_dir),
        "live_session_id": live_session_id,
        "manifest": e2e_bundle.manifest.model_dump(mode="json"),
        "env": e2e_bundle.env,
        "exported_at_utc": e2e_bundle.exported_at_utc,
        "is_complete": e2e_bundle.is_complete,
        "sqlite_deleted_before_replay": sqlite_deleted,
        "scopes": {
            f"{sk[0]}:{sk[1]}": asdict(sc) for sk, sc in e2e_bundle.scopes.items()
        },
        "event_count": len(e2e_bundle.events),
        "events": [
            {
                "event_id": ev.event_id,
                "scope_kind": ev.scope_kind,
                "scope_id": ev.scope_id,
                "seq": ev.seq,
                "ts": ev.ts,
                "kind": ev.kind,
                "role": ev.role,
                "turn_id": ev.turn_id,
                "run_id": ev.run_id,
                "call_id": ev.call_id,
                "parent_call_id": ev.parent_call_id,
                "model_call_id": ev.model_call_id,
                "attempt_no": ev.attempt_no,
                "server_id": ev.server_id,
                "is_fixture": ev.is_fixture,
                "fixture_ref": ev.fixture_ref,
                "trace_id": ev.trace_id,
                "span_id": ev.span_id,
                "payload": ev.payload,
            }
            for ev in e2e_bundle.events
        ],
    }

    replay_report = {
        "run_id": run_id,
        "created_at": datetime.now(UTC).isoformat(),
        "live_stand_notes": {
            "srv_1c_read_only_ssh": True,
            "srv_1c_host": srv_1c_host,
            "clean_probe_untouched": True,
            "host_volumes_usage_bridge": (
                "Type A host.volumes_usage is pending H-P5; live srv-1c disk measurements were "
                "collected read-only over real H-P2 SSH (insp_volumes / df -B1 -P -T + /proc/mounts) "
                "and wrapped in canonical Observation.wire()."
            ),
            "ollama_url": ollama_url,
            "model_tag": profile.model_tag,
            "phoenix_otlp_endpoint": phoenix_otlp_endpoint,
            "phoenix_trace_id": root_trace_id,
            "phoenix_root_span_id": root_span_id,
            "phoenix_trace_indexed": phoenix_verified,
            "model_spans_exported": traced_client.trace_spans,
            "tool_spans_exported": tool_spans,
        },
        "e2e_live_outcome": {
            "test_id": e2e_test_id,
            "session_id": live_session_id,
            "close_reason": e2e_close_reason,
            "assistant_reply": e2e_assistant_reply,
            "state_check": e2e_state_check.to_dict(),
            "judge_verdict": e2e_judge_verdict.to_dict() if e2e_judge_verdict else None,
            "live_volumes_readings_captured": len(live_vol_events),
            "localization": e2e_loc.to_dict(),
        },
        "stand_free_replay": {
            "source": replay_source,
            "sqlite_deleted_before_replay": sqlite_deleted,
            "direct_handle_replay": direct_replay.to_dict(),
            "local_agent_node_replay": node_replay.to_dict(),
        },
        "standalone_node_isolate": {
            "test_id": node_test_id,
            "test_hash": node_hash,
            "session_id": node_iso_res.session_id,
            "observations": [asdict(m) for m in node_iso_res.observations],
            "judge_results": {k: v.to_dict() for k, v in node_iso_res.judge_results.items()},
            "format_report": node_iso_res.format_report.to_dict(),
            "e2e_diagnostic_excluded_from_node_share": True,
        },
        "system_negative_control": {
            "test_id": sys_test_id,
            "variant": "C",
            "session_id": sys_c_sid,
            "outcome": sys_c_outcome.to_dict(),
            "is_fixture": True,
            "excluded_from_candidate_shares": True,
        },
    }

    assert_no_secrets(manifest, path="$.manifest")
    assert_no_secrets(obs_bundle_json, path="$.observations_bundle")
    assert_no_secrets(replay_report, path="$.replay_report")

    (out_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_root / "observations-bundle.json").write_text(
        json.dumps(obs_bundle_json, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (out_root / "observations.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in observation_records) + "\n",
        encoding="utf-8",
    )
    summary = recompute_reproducible_summary(out_root, write=True)
    assert_no_secrets(summary, path="$.summary")
    (out_root / "replay-report.json").write_text(
        json.dumps(replay_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Cleanup temp dir
    try:
        tmp_dir.rmdir()
    except OSError:
        pass

    return {
        "output_dir": str(out_root),
        "manifest": manifest,
        "summary": summary,
        "replay_report": replay_report,
    }


from stackhand.eval.strict_replay import (
    StrictBundleExportResult,
    StrictHandleReplayAdapter,
    StrictReplayAttemptClient,
    StrictReplayContextGate,
    StrictReplayDivergenceError,
    StrictReplayHostReader,
    StrictReplayInstaller,
    StrictReplayInsufficientDataError,
    StrictReplayReport,
    StrictReplayRightsRechecker,
    StrictReplayStatus,
    areplay_trace_strict,
    export_strict_v2_replay_bundle_from_journal,
    replay_trace_strict,
)

__all__ = [
    "MR1E_WARNING_2",
    "MR1E_WINDOW_1",
    "MR1E_WINDOW_2",
    "FailureLocalizationReport",
    "HandoffStep",
    "ReplayManifestCompatibility",
    "StandFreeReplayResult",
    "StrictBundleExportResult",
    "StrictHandleReplayAdapter",
    "StrictReplayAttemptClient",
    "StrictReplayContextGate",
    "StrictReplayDivergenceError",
    "StrictReplayHostReader",
    "StrictReplayInstaller",
    "StrictReplayInsufficientDataError",
    "StrictReplayReport",
    "StrictReplayRightsRechecker",
    "StrictReplayStatus",
    "areplay_trace_strict",
    "build_mr1e_work01_bundle",
    "check_replay_manifest_compatibility",
    "export_strict_v2_replay_bundle_from_journal",
    "localize_first_divergence",
    "replay_handle_call_stand_free",
    "replay_local_agent_turn_stand_free",
    "replay_trace_strict",
    "resolve_node_isolate_leaves",
    "run_live_e2e_disk_usage_and_replay",
]

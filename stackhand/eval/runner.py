"""Unified evaluation runner, production node-isolate harness, I06 queue, and scripted user driver (E05).

Implements ``docs/canon/design/runner.md``, ``docs/canon/contracts/eval-case.md``, and
``docs/canon/contracts/eval-results.md``:
- Single unified configuration and target selector across ``node-isolate``, ``e2e``, ``system``,
  and ``chain`` (baseline vs experiment differ only by configuration flags).
- Pre-run applicability, exclusion reporting, ``tests/inventory.jsonl`` SHA-256 verification, and
  strict non-fabrication (missing ``expected`` fixture ONLY still executes, preserves original
  ``test_hash``, scores independent checks, keeps denominator, and marks dependent checks
  ``incomplete`` with ``model_error=False``).
- Production ``node-isolate`` execution over real ``stackhand.agents`` context assembly + dispatcher
  + quotas, real ``stackhand.inference.TurnRunner`` + ``JournalStoreTurnObserver``, real
  ``stackhand.handles`` ``Observation.wire()`` / ``HandleError.wire()`` fixture injection
  (``is_fixture=True`` on handle returns, ``is_fixture=False`` on candidate model turns, zero SSH).
- Strict finite ``I06`` ``ScriptedAttemptClient`` queue (``is_fixture=True``) failing system checks
  on BOTH extra attempts past exhaustion AND leftover unconsumed queue items.
- Live ``e2e`` and ``chain`` ``ScriptedUserDriver`` validating ``pending.kind``, fresh ``pending.id``,
  and card ``revision`` before every input, halting without sending on mismatch/stale card/closed chat.
- Reproducible ``runs/<id>/`` artifact writer (``manifest.json``, ``observations.jsonl``,
  ``summary.json``) with ``assert_no_secrets`` guard and stand-free summary recomputation.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import inspect
import json
import os
import re
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from stackhand.agents import (
    AddGraphState,
    ContextAssemblyError,
    CuratorQuotas,
    DeliveredReplyEvent,
    DispatchDecision,
    ExecutedActionEvent,
    HandleExecutionOutput,
    InspectorQuotas,
    JournalStoreDispatchSink,
    LocalAgentQuotas,
    LocalAgentRunState,
    OrchestratorQuotas,
    RoleName,
    RoleTurnEventSink,
    RoleTurnHandle,
    TelemetryParentContext,
    TurnMetadata,
    WaitResolutionEvent,
    WorkGraphState,
    adispatch_turn,
    assemble_curator_input,
    assemble_inspector_input,
    assemble_local_agent_input,
    assemble_orchestrator_input,
    begin_role_turn,
    compose_turn_event_sinks,
    make_journal_turn_event_sink,
    project_curator_others,
    project_inspector_artifact,
    project_inspector_form,
    project_local_agent_server,
    project_orchestrator_servers,
)
from stackhand.agents.observability import extract_telemetry_meta_dict
from stackhand.agents.prompts import (
    PROMPTS_DIR as DEFAULT_ROLE_PROMPTS_DIR,
)
from stackhand.agents.prompts import (
    load_instruction_file,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore, ModelDispatchValidationRow, assert_no_secrets
from stackhand.app.servers import TransportCredentials
from stackhand.app.sessions import SessionManager
from stackhand.eval.inventory import (
    load_inventory,
    load_registry,
)
from stackhand.eval.judge import (
    ALL_RUBRICS,
    FORBIDDEN_JUDGE_KEYS,
    CodexJudgeClient,
    JudgeClientProtocol,
    JudgeManifestConfig,
    JudgeVerdict,
    assert_stand_only_judge_material,
    build_judge_messages,
    local_error_group_key,
)
from stackhand.eval.package import (
    EVAL_FORMAT_VERSION,
    LoadedPackage,
    LoadedVariant,
    PackageDiagnostic,
    ResolvedChain,
    load_inventory_hashes,
    load_test_package,
    resolve_chain,
)
from stackhand.eval.results import (
    METHODOLOGY_VERSION,
    normalize_model_manifest_block,
    recompute_reproducible_summary,
)
from stackhand.eval.sandbox import (
    IsolationUnitKey,
    PreparedSandboxUnit,
    SandboxManager,
    StandName,
    StandPrepIncompleteError,
)
from stackhand.eval.scoring import (
    DIAGNOSTIC_METRICS,
    CheckResult,
    FormatScoreReport,
    JournalCompleteness,
    MetricObservation,
    NormalizedEvent,
    SystemOutcomeRecord,
    build_run_summary,
    evaluate_rb_metric,
    normalize_journal_events,
    score_format_events,
)
from stackhand.handles import (
    HANDLES_BY_NAME,
    HandleError,
    Observation,
    available,
    get_handle,
    validate_handle_arguments,
)
from stackhand.handles.telemetry import build_validation_error_meta
from stackhand.inference import (
    AttemptClient,
    BuildProfile,
    ContextBudgetGate,
    ContextBudgetResult,
    ContextGateProtocol,
    JournalStoreTurnObserver,
    ModelConfig,
    ModelInput,
    NotSent,
    OllamaAttempt,
    PreparedRequest,
    Reply,
    RunBuildIdentity,
    ScriptedAttemptClient,
    ScriptedProvenance,
    ScriptedQueueExhaustedError,
    ScriptedQueueLeftoverError,
    ScriptedScenarioError,
    SessionCallBudget,
    TurnContext,
    TurnRunner,
    check_eval_variant_ready,
    get_build_profile,
    hash_prompt_instruction,
    make_scripted_failure,
    make_scripted_raw_reply,
    make_scripted_tool_reply,
)
from stackhand.observability.contracts import ToolClass

EvalMode = Literal["node-isolate", "e2e", "system", "chain", "all"]
EvalPortion = Literal["minimum", "1c-db", "system", "all"]

SEED_SCHEME = "sha256_u31(test_id\\x00repeat)"

PROMPT_CANDIDATE_ENV_VAR = "STACKHAND_PROMPT_CANDIDATE"
HANDLE_VARIANT_ENV_VAR = "STACKHAND_HANDLE_VARIANT"
BASELINE_PROMPT_CANDIDATE_ALIASES: frozenset[str] = frozenset({"", "default", "baseline"})

ROLE_PROMPT_FILES: dict[str, str] = {
    "orchestrator": "orchestrator.md",
    "local": "local_agent.md",
    "local_agent": "local_agent.md",
    "inspector": "inspector.md",
    "curator": "curator.md",
}

_CANONICAL_PROMPT_SPECS: tuple[tuple[str, RoleName, str], ...] = (
    ("orchestrator", "orchestrator", "orchestrator.md"),
    ("local", "local_agent", "local_agent.md"),
    ("inspector", "inspector", "inspector.md"),
    ("curator", "curator", "curator.md"),
)

_TERMINAL_JUDGE_REPLY_TOOLS: frozenset[str] = frozenset(
    {
        "answer",
        "escalate",
        "answer-user",
        "ask-user",
        "reject",
        "QA",
        "confirmation",
        "deny",
    }
)

_JUDGE_SECRET_KEY_SUBSTRINGS: tuple[str, ...] = (
    "ssh_key",
    "ssh-key",
    "ssh.key",
    "private_key",
    "private-key",
    "private.key",
    "phoenix_api_key",
    "phoenix-api-key",
    "password",
    "passwd",
    "secret",
    "api_key",
    "api-key",
    "access_token",
    "access-token",
    "auth_token",
    "auth-token",
)

_PEM_PRIVATE_KEY_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)",
    re.IGNORECASE,
)


class PromptCandidateNotFoundError(FileNotFoundError):
    """Raised loudly when a named prompt candidate directory or role prompt file is missing."""


def resolve_prompt_candidate(prompt_candidate: str | None = None) -> str:
    """Resolve effective prompt candidate with CLI/explicit argument taking precedence over env var.

    - ``None`` checks ``STACKHAND_PROMPT_CANDIDATE``; unset/empty/``"default"``/``"baseline"``
      resolve to ``"baseline"`` (default ``stackhand/agents/prompts/{role}.md``).
    - Explicit ``""`` / ``"default"`` / ``"baseline"`` forces ``"baseline"`` even when
      ``STACKHAND_PROMPT_CANDIDATE`` is set in the environment.
    - Named candidates (e.g. ``cand_1_bookended``) are validated against path traversal.
    """
    raw = os.environ.get(PROMPT_CANDIDATE_ENV_VAR) if prompt_candidate is None else prompt_candidate
    cleaned = str(raw).strip() if raw is not None else ""
    if cleaned.lower() in BASELINE_PROMPT_CANDIDATE_ALIASES:
        return "baseline"
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or cleaned in (".",):
        raise ValueError(f"Invalid prompt candidate name {cleaned!r}: must be a simple directory name")
    return cleaned


def resolve_handle_variant(handle_variant: str | None = None) -> str | None:
    """Resolve optional handle catalog variant label (CLI takes precedence over ``STACKHAND_HANDLE_VARIANT``)."""
    raw = os.environ.get(HANDLE_VARIANT_ENV_VAR) if handle_variant is None else handle_variant
    cleaned = str(raw).strip() if raw is not None else ""
    if cleaned.lower() in BASELINE_PROMPT_CANDIDATE_ALIASES:
        return None
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or cleaned in (".",):
        raise ValueError(f"Invalid handle variant name {cleaned!r}: must be a simple identifier")
    return cleaned


@contextlib.contextmanager
def scoped_eval_variant_env(
    *,
    prompt_candidate: str | None = None,
    handle_variant: str | None = None,
) -> Iterator[tuple[str, str | None]]:
    """Temporarily bind ``STACKHAND_PROMPT_CANDIDATE`` / ``STACKHAND_HANDLE_VARIANT`` and restore on exit."""
    resolved_prompt = resolve_prompt_candidate(prompt_candidate)
    resolved_handle = resolve_handle_variant(handle_variant)
    prev_prompt = os.environ.get(PROMPT_CANDIDATE_ENV_VAR)
    prev_handle = os.environ.get(HANDLE_VARIANT_ENV_VAR)
    try:
        if resolved_prompt == "baseline":
            os.environ.pop(PROMPT_CANDIDATE_ENV_VAR, None)
        else:
            os.environ[PROMPT_CANDIDATE_ENV_VAR] = resolved_prompt
        if resolved_handle is None:
            os.environ.pop(HANDLE_VARIANT_ENV_VAR, None)
        else:
            os.environ[HANDLE_VARIANT_ENV_VAR] = resolved_handle
        yield resolved_prompt, resolved_handle
    finally:
        if prev_prompt is None:
            os.environ.pop(PROMPT_CANDIDATE_ENV_VAR, None)
        else:
            os.environ[PROMPT_CANDIDATE_ENV_VAR] = prev_prompt
        if prev_handle is None:
            os.environ.pop(HANDLE_VARIANT_ENV_VAR, None)
        else:
            os.environ[HANDLE_VARIANT_ENV_VAR] = prev_handle


def _sanitize_judge_evidence_value(value: Any) -> Any:
    """Recursively strip secrets, PEM private keys, and model ``thinking`` fields from judge evidence."""
    if isinstance(value, (SecretStr, TransportCredentials)):
        return "[REDACTED_SECRET]"
    if isinstance(value, str):
        if _PEM_PRIVATE_KEY_BLOCK_RE.search(value):
            return _PEM_PRIVATE_KEY_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", value)
        return value
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            k_str = str(k)
            k_low = k_str.strip().lower()
            if k_low in FORBIDDEN_JUDGE_KEYS:
                continue
            if any(sub in k_low for sub in _JUDGE_SECRET_KEY_SUBSTRINGS):
                continue
            cleaned[k_str] = _sanitize_judge_evidence_value(v)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_judge_evidence_value(item) for item in value]
    if isinstance(value, tuple):
        return [_sanitize_judge_evidence_value(item) for item in value]
    return value


def merge_node_isolate_tool_calls(
    preseeded_tool_calls: Sequence[Any] | None,
    new_events: Sequence[NormalizedEvent],
    *,
    include_delegate: bool = True,
) -> list[dict[str, Any]]:
    """Merge pre-seeded ``input_data['tool_calls']`` with newly executed ``tool.finished`` observations (E-BUG-5).

    - Preserves pre-seeded tool calls in order and deduplicates newly executed ``tool.finished``
      events cleanly by non-empty ``call_id``.
    - Includes newly executed handle observations (``name`` containing ``'.'``) and optional
      ``delegate`` calls with ``call_id``, ``seq``, ``tool``, ``handle``, ``arguments``,
      ``executed``, ``outcome``, and ``result`` / ``error`` / ``wire``.
    - Excludes terminal candidate-reply actions (``answer``, ``escalate``, ``answer-user``,
      ``ask-user``, ``reject``, ``QA``, ``confirmation``, ``deny``) so the candidate's own
      reply is never confused with factual evidence.
    - Sanitizes secrets, PEM keys, and ``thinking`` fields so ``assert_stand_only_judge_material``
      passes 100%.
    """
    merged: list[dict[str, Any]] = []
    seen_call_ids: set[str] = set()

    for item in preseeded_tool_calls or ():
        if isinstance(item, Mapping):
            san = _sanitize_judge_evidence_value(dict(item))
            cid = str(san.get("call_id") or "").strip()
            if cid:
                if cid in seen_call_ids:
                    continue
                seen_call_ids.add(cid)
            merged.append(san)

    for ev in sorted(new_events, key=lambda e: e.seq):
        if ev.kind != "tool.finished":
            continue
        if ev.payload.get("executed") is False:
            continue
        tname = str(ev.payload.get("name") or "").strip()
        if not tname or tname in _TERMINAL_JUDGE_REPLY_TOOLS:
            continue
        if tname == "delegate" and not include_delegate:
            continue

        cid = str(ev.call_id or ev.payload.get("call_id") or "").strip()
        if cid and cid in seen_call_ids:
            continue

        raw_args = ev.payload.get("args")
        args_clean = (
            _sanitize_judge_evidence_value(dict(raw_args))
            if isinstance(raw_args, Mapping)
            else {}
        )
        entry: dict[str, Any] = {
            "call_id": cid or None,
            "seq": ev.seq,
            "tool": tname,
            "arguments": args_clean,
            "executed": bool(ev.payload.get("executed", True)),
            "outcome": ev.payload.get("outcome"),
        }
        if "." in tname:
            entry["handle"] = tname
        if ev.payload.get("result") is not None:
            entry["result"] = _sanitize_judge_evidence_value(ev.payload.get("result"))
        if ev.payload.get("error") is not None:
            entry["error"] = _sanitize_judge_evidence_value(ev.payload.get("error"))
        if ev.payload.get("wire") is not None and "result" not in entry and "error" not in entry:
            entry["wire"] = _sanitize_judge_evidence_value(ev.payload.get("wire"))

        if cid:
            seen_call_ids.add(cid)
        merged.append(entry)

    assert_stand_only_judge_material(merged, path="$.Материал.tool_calls")
    return merged

_FORBIDDEN_MODEL_INPUT_MARKERS: tuple[str, ...] = (
    "expected_action",
    "metric-local-handle-choice",
    "metric-orch-clarify-",
    "orch-clarify-A",
    "orch-clarify-B",
    "orch-clarify-C",
)


# ---------------------------------------------------------------------------
# Deterministic Seed & Unified Configuration (Inv 1 & Inv 5)
# ---------------------------------------------------------------------------


def compute_seed(test_id: str, repeat: int) -> int:
    """Deterministic positive 31-bit integer seed ``f(test_id, repeat)``."""
    if not isinstance(test_id, str) or not test_id.strip():
        raise ValueError("test_id must be a non-empty string")
    if isinstance(repeat, bool) or not isinstance(repeat, int) or repeat < 1:
        raise ValueError(f"repeat must be a positive integer, got {repeat!r}")
    digest = hashlib.sha256(f"{test_id}\x00{repeat}".encode()).digest()
    val = int.from_bytes(digest[:4], "big") & 0x7FFFFFFF
    return val if val > 0 else 1


def compute_dataset_hash(tests_dir: Path | str) -> str:
    """Compute deterministic SHA-256 fingerprint of ``tests/inventory.jsonl`` when present."""
    inv = Path(tests_dir) / "inventory.jsonl"
    if inv.is_file():
        return hashlib.sha256(inv.read_bytes()).hexdigest()
    return hashlib.sha256(b"").hexdigest()


def load_role_prompts(
    prompts_dir: Path | str | None = None,
    *,
    prompt_candidate: str | None = None,
) -> tuple[dict[str, str], dict[str, str]]:
    """Load all 4 canonical production role prompts and compute their exact Group A SHA-256 hashes (E-BUG-6).

    - Defaults to ``stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md``
      via ``stackhand.agents.prompts.load_instruction_file``.
    - Supports named prompt candidates via explicit ``prompt_candidate`` (highest precedence)
      or ``STACKHAND_PROMPT_CANDIDATE`` env var, resolving
      ``<prompts_dir>/candidates/<name>/{role}.md`` and failing loudly with
      :class:`PromptCandidateNotFoundError` if any candidate directory or role file is missing.
    """
    resolved_candidate = resolve_prompt_candidate(prompt_candidate)
    base_root = Path(prompts_dir) if prompts_dir is not None else DEFAULT_ROLE_PROMPTS_DIR
    texts: dict[str, str] = {}
    hashes: dict[str, str] = {}

    if resolved_candidate != "baseline":
        cand_root = base_root / "candidates" / resolved_candidate
        if not cand_root.is_dir():
            raise PromptCandidateNotFoundError(
                f"Prompt candidate directory not found for {resolved_candidate!r}: {cand_root}"
            )
        for canonical_role, agent_role, filename in _CANONICAL_PROMPT_SPECS:
            p = cand_root / filename
            if not p.is_file():
                raise PromptCandidateNotFoundError(
                    f"Prompt candidate {resolved_candidate!r} missing required prompt file "
                    f"for role {agent_role!r}: {p}"
                )
            try:
                tpl = load_instruction_file(agent_role, p)
            except ContextAssemblyError as exc:
                raise PromptCandidateNotFoundError(
                    f"Prompt candidate {resolved_candidate!r} has invalid/empty prompt "
                    f"for role {agent_role!r}: {p}"
                ) from exc
            texts[canonical_role] = tpl.text
            hashes[canonical_role] = tpl.version_hash
        return texts, hashes

    is_default_agents_dir = base_root.resolve() == DEFAULT_ROLE_PROMPTS_DIR.resolve()
    for canonical_role, agent_role, filename in _CANONICAL_PROMPT_SPECS:
        p = base_root / filename
        if not p.is_file() and canonical_role == "local" and not is_default_agents_dir:
            legacy_local = base_root / "local-agent.md"
            if legacy_local.is_file():
                p = legacy_local
        if not p.is_file():
            raise FileNotFoundError(
                f"Role prompt file not found for {agent_role!r}: {p}"
            )
        tpl = load_instruction_file(agent_role, p)
        texts[canonical_role] = tpl.text
        hashes[canonical_role] = tpl.version_hash
    return texts, hashes


@dataclass(frozen=True)
class EvalRunConfig:
    """Single unified configuration model for all modes and baseline/experiment comparisons."""

    tests_dir: Path = field(default_factory=lambda: Path("tests"))
    runs_dir: Path = field(default_factory=lambda: Path("runs"))
    eval_docs_dir: Path = field(default_factory=lambda: Path("docs/evaluation"))
    prompts_dir: Path = field(default_factory=lambda: DEFAULT_ROLE_PROMPTS_DIR)
    prompt_candidate: str | None = None
    handle_variant: str | None = None
    mode: EvalMode = "all"
    portion: EvalPortion = "minimum"
    test_ids: tuple[str, ...] = ()
    codes: tuple[str, ...] = ()
    variants: tuple[str, ...] = ()
    repeats: int = 1
    model_profile: str = "qwen38-27b"
    model_tag: str | None = None
    ollama_url: str = "http://127.0.0.1:11434"
    temperature: float | None = None
    think: str | bool | None = None
    judge_enabled: bool = False
    codex_bin: str = "codex"
    run_id: str | None = None
    label: str = "baseline"
    max_node_steps: int = 8
    dry_run: bool = False

    def resolved_run_id(self) -> str:
        if self.run_id:
            return self.run_id
        ts = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        return f"{ts}-{self.label}-{uuid4().hex[:6]}"


# ---------------------------------------------------------------------------
# Unified Selection & Pre-Run Verification (F03-T01 & F03-T02)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SelectedTarget:
    """One deduplicated selected leaf package with preserved codes, step, and pre-run applicability."""

    test_id: str
    kind: str | None
    role: str | None
    codes: tuple[str, ...]
    matched_codes: tuple[str, ...]
    step: int | None
    package: LoadedPackage
    applicable_variants: tuple[str, ...]
    excluded_variants: tuple[dict[str, Any], ...]
    effective_test_hash: str | None
    hash_verified: bool
    is_chain: bool = False
    resolved_chains: dict[str, ResolvedChain] = field(default_factory=dict)


@dataclass
class SelectionPlan:
    """Complete pre-run selection, applicability, exclusions, denominators, and diagnostics."""

    targets: list[SelectedTarget] = field(default_factory=list)
    diagnostics: list[PackageDiagnostic] = field(default_factory=list)
    exclusions: list[dict[str, Any]] = field(default_factory=list)
    expected_units_by_metric: dict[str, list[tuple[str, int, tuple[str, ...]]]] = field(
        default_factory=dict
    )
    unknown_coverage_metrics: set[str] = field(default_factory=set)

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected_count": len(self.targets),
            "targets": [
                {
                    "test_id": t.test_id,
                    "kind": t.kind,
                    "role": t.role,
                    "codes": list(t.codes),
                    "matched_codes": list(t.matched_codes),
                    "step": t.step,
                    "is_chain": t.is_chain,
                    "effective_test_hash": t.effective_test_hash,
                    "hash_verified": t.hash_verified,
                    "applicable_variants": list(t.applicable_variants),
                    "excluded_variants": list(t.excluded_variants),
                }
                for t in self.targets
            ],
            "exclusions": list(self.exclusions),
            "diagnostics": [asdict(d) for d in self.diagnostics],
        }


def _load_scenarios_json(tests_dir: Path) -> dict[str, Any]:
    path = tests_dir / "scenarios.json"
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _matches_mode(pkg: LoadedPackage, mode: EvalMode, *, explicit: bool) -> bool:
    if mode == "all":
        return True
    if mode == "chain":
        return pkg.chain_path is not None
    if mode == "e2e":
        if explicit:
            return pkg.kind == "e2e"
        return pkg.kind == "e2e" and pkg.chain_path is None and pkg.chain_turn_of is None
    return pkg.kind == mode


def _matches_portion(variant: LoadedVariant, kind: str | None, portion: EvalPortion) -> bool:
    if portion == "all":
        return True
    if kind == "system" and portion == "system":
        return True
    return variant.portion == portion


def select_eval_targets(config: EvalRunConfig) -> SelectionPlan:
    """Resolve test selection by explicit ``test_ids``, scenario ``codes``, or ``mode``/``portion``.

    Guarantees (``F03-T01``, ``F03-T02``):
    - Explicit ``test_id`` loads ``tests/<id>/config.yaml`` directly (including uncoded leaves).
    - Unknown ``test_id`` never creates a phantom leaf; emits diagnostic with ``missing_package``.
    - Scenario codes resolve through ``_registry.jsonl`` / ``scenarios.json`` preserving ``step``;
      code with only ``node-isolate`` leaves adds ZERO spurious ``e2e`` leaves; multi-code leaves
      are deduplicated by ``test_id`` so each executes ONCE per repeat; ``SYS`` selects ``system``.
    - Pre-run verifies SHA-256 against ``tests/inventory.jsonl`` and locks metric denominators and
      exclusions BEFORE execution.
    """
    tests_dir = Path(config.tests_dir).resolve()
    inv_hashes = load_inventory_hashes(tests_dir)
    plan = SelectionPlan()

    # Ordered list of (test_id, matched_codes, step_override, explicit_flag)
    ordered_ids: list[str] = []
    matched_codes_map: dict[str, list[str]] = defaultdict(list)
    step_map: dict[str, int | None] = {}
    explicit_ids: set[str] = set()

    def _add_candidate(tid: str, *, code: str | None = None, step: int | None = None, explicit: bool = False) -> None:
        clean = tid.strip("/")
        if clean not in matched_codes_map:
            ordered_ids.append(clean)
            step_map[clean] = step
        elif step_map[clean] is None and step is not None:
            step_map[clean] = step
        if code is not None and code not in matched_codes_map[clean]:
            matched_codes_map[clean].append(code)
        else:
            matched_codes_map.setdefault(clean, [])
        if explicit:
            explicit_ids.add(clean)

    # 1. Explicit test_ids
    for tid in config.test_ids:
        _add_candidate(tid, explicit=True)

    # 2. Scenario codes via _registry.jsonl + scenarios.json
    if config.codes:
        registry_entries = load_registry(tests_dir) if (tests_dir / "_registry.jsonl").is_file() else []
        scenarios_doc = _load_scenarios_json(tests_dir)
        by_code: dict[str, list[tuple[str, int | None]]] = defaultdict(list)
        for entry in registry_entries:
            by_code[entry.code].append((entry.path, entry.step))

        # Cross-fill from scenarios.json if _registry.jsonl wasn't present
        if not by_code and isinstance(scenarios_doc.get("scenarios"), list):
            for sc in scenarios_doc["scenarios"]:
                sc_code = sc.get("code")
                if not isinstance(sc_code, str):
                    continue
                for link in sc.get("links") or []:
                    if isinstance(link, Mapping) and isinstance(link.get("path"), str):
                        by_code[sc_code].append((link["path"], link.get("step")))

        for code in config.codes:
            rows = by_code.get(code)
            if not rows:
                plan.diagnostics.append(
                    PackageDiagnostic(
                        code="unknown_scenario_code",
                        message=f"Scenario code {code!r} not found in _registry.jsonl / scenarios.json",
                        test_id=code,
                    )
                )
                continue
            for path, step in rows:
                _add_candidate(path, code=code, step=step, explicit=False)

    # 3. Default selection from inventory.jsonl when neither test_ids nor codes given
    if not config.test_ids and not config.codes and (tests_dir / "inventory.jsonl").is_file():
        for rec in load_inventory(tests_dir):
            # Skip chain turn sub-leaves in top-level sweeps (chains run via chain/01..07)
            if rec.chain_turn_of is not None:
                continue
            _add_candidate(rec.path, step=rec.step, explicit=False)

    # Load packages, verify hashes, lock applicability & denominators
    metric_leaf_variants: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))

    for tid in ordered_ids:
        is_explicit = tid in explicit_ids
        pkg = load_test_package(tests_dir, tid, inventory_hashes=inv_hashes)
        if not pkg.variants and not pkg.executable:
            # Unknown / missing / fatally corrupt package -> record diagnostic ONLY, never create phantom leaf!
            plan.diagnostics.extend(pkg.all_diagnostics)
            continue

        # Apply mode filter unless explicit test_id was requested with mode="all"
        if not _matches_mode(pkg, config.mode, explicit=is_explicit):
            continue

        # Hash verification against tests/inventory.jsonl (NEVER fabricate hash on missing expected!)
        expected_hash = inv_hashes.get(tid) or pkg.expected_test_hash
        hash_verified = False
        effective_hash: str | None = None
        if pkg.computed_test_hash is not None:
            if expected_hash is None:
                effective_hash = pkg.computed_test_hash
                hash_verified = True
            elif pkg.computed_test_hash == expected_hash:
                effective_hash = expected_hash
                hash_verified = True
            else:
                effective_hash = expected_hash
                hash_verified = False
                plan.diagnostics.append(
                    PackageDiagnostic(
                        code="test_hash_mismatch",
                        message=(
                            f"Computed SHA-256 {pkg.computed_test_hash} != inventory.jsonl "
                            f"expected {expected_hash} for {tid}"
                        ),
                        test_id=tid,
                        expected_test_hash=expected_hash,
                    )
                )
        else:
            # Partial/damaged package (e.g. missing expected fixture ONLY) -> keep original inventory hash!
            effective_hash = expected_hash
            hash_verified = False

        applicable_vars: list[str] = []
        excluded_vars: list[dict[str, Any]] = []
        resolved_chains: dict[str, ResolvedChain] = {}

        for vkey, lvar in pkg.variants.items():
            if config.variants and vkey not in config.variants:
                continue
            if lvar.is_excluded:
                ex = {
                    "test_id": tid,
                    "variant": vkey,
                    "portion": lvar.portion,
                    "reason": lvar.exclude_reason,
                }
                excluded_vars.append(ex)
                plan.exclusions.append(ex)
                continue
            if not is_explicit and not config.codes and not _matches_portion(lvar, pkg.kind, config.portion):
                ex = {
                    "test_id": tid,
                    "variant": vkey,
                    "portion": lvar.portion,
                    "reason": f"outside_portion:{config.portion}",
                }
                excluded_vars.append(ex)
                plan.exclusions.append(ex)
                continue

            # Variant is applicable (even if input or expected fixture is damaged — keep denominator!)
            applicable_vars.append(vkey)
            if lvar.diagnostics:
                plan.diagnostics.extend(lvar.diagnostics)

            if pkg.chain_path is not None or lvar.chain_path is not None:
                rc = resolve_chain(tests_dir, tid, vkey, inventory_hashes=inv_hashes)
                resolved_chains[vkey] = rc
                if rc.diagnostics:
                    plan.diagnostics.extend(rc.diagnostics)

            # Lock metric applicability pre-run!
            if pkg.kind == "node-isolate":
                for mname in lvar.metrics:
                    metric_leaf_variants[mname][tid].append(vkey)
                for mname in lvar.diagnostic_metrics:
                    if mname in DIAGNOSTIC_METRICS:
                        metric_leaf_variants[mname][tid].append(vkey)
            elif pkg.kind == "e2e" and pkg.chain_path is None:
                metric_leaf_variants["e2e-expected-state"][tid].append(vkey)
                metric_leaf_variants["e2e"][tid].append(vkey)

        if not applicable_vars and not excluded_vars and not pkg.diagnostics:
            continue

        if pkg.diagnostics:
            plan.diagnostics.extend(pkg.diagnostics)

        step = pkg.step if pkg.step is not None else step_map.get(tid)
        plan.targets.append(
            SelectedTarget(
                test_id=tid,
                kind=pkg.kind,
                role=pkg.role,
                codes=pkg.codes,
                matched_codes=tuple(matched_codes_map.get(tid, ())),
                step=step,
                package=pkg,
                applicable_variants=tuple(applicable_vars),
                excluded_variants=tuple(excluded_vars),
                effective_test_hash=effective_hash,
                hash_verified=hash_verified,
                is_chain=pkg.chain_path is not None,
                resolved_chains=resolved_chains,
            )
        )

    # Expand metric denominators across repeats
    for mname, leaf_map in sorted(metric_leaf_variants.items()):
        units: list[tuple[str, int, tuple[str, ...]]] = []
        for tid in sorted(leaf_map.keys()):
            vtuple = tuple(leaf_map[tid])
            for rep in range(1, config.repeats + 1):
                units.append((tid, rep, vtuple))
        plan.expected_units_by_metric[mname] = units

    return plan


# ---------------------------------------------------------------------------
# Strict Finite I06 Scripted Model Helpers (wired directly to stackhand.inference.scripted)
# ---------------------------------------------------------------------------


def build_scripted_tool_reply(
    tool_name: str,
    arguments: Mapping[str, Any],
    *,
    call_id: str | None = None,
    content: str = "",
    thinking: str | None = None,
    elapsed_ns: int = 1_000_000,
) -> Reply:
    """Build a canonical Group I scripted ``Reply`` with one native tool call."""
    return make_scripted_tool_reply(
        tool_name,
        arguments,
        call_id=call_id,
        thinking=thinking,
        content=content,
        elapsed_ns=elapsed_ns,
    )


def build_scripted_text_reply(
    content: str,
    *,
    thinking: str | None = None,
    elapsed_ns: int = 1_000_000,
) -> Reply:
    """Build a plain-text (no tool call) scripted ``Reply`` via Group I's codec."""
    return make_scripted_raw_reply(
        content=content,
        tool_calls=None,
        thinking=thinking,
        elapsed_ns=elapsed_ns,
    )


class PermissiveContextGate:
    """Fast local ``ContextGateProtocol`` computing UTF-8 byte/4 token estimate for offline tests."""

    def __init__(
        self,
        *,
        num_ctx: int = 65536,
        num_predict: int = 8192,
        token_counter: Callable[[PreparedRequest], int] | None = None,
        profile: BuildProfile | None = None,
    ) -> None:
        self._num_ctx = num_ctx
        self._num_predict = num_predict
        self._token_counter = token_counter
        self._profile = profile or get_build_profile("qwen38-27b")

    def check_prepared(
        self,
        prepared: PreparedRequest,
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
    ) -> ContextBudgetResult:
        ctx = num_ctx if num_ctx is not None else self._num_ctx
        pred = num_predict if num_predict is not None else self._num_predict
        max_in = ctx - pred
        body_text = prepared.body.decode("utf-8")
        tokens = (
            self._token_counter(prepared)
            if self._token_counter is not None
            else max(1, len(body_text) // 4)
        )
        allowed = tokens <= max_in
        body_sha = hashlib.sha256(prepared.body).hexdigest()
        return ContextBudgetResult(
            allowed=allowed,
            prepared=prepared,
            rendered_prompt=body_text,
            rendered_sha256=body_sha,
            request_body_sha256=body_sha,
            input_tokens=tokens,
            output_reserve=pred,
            num_ctx=ctx,
            max_input_tokens=max_in,
            not_sent=None
            if allowed
            else NotSent(reason="context_overflow", input_tokens=tokens, attempts_sent=0),
            profile=self._profile,
        )


# ---------------------------------------------------------------------------
# Production Node-Isolate Harness (F03-T03)
# ---------------------------------------------------------------------------


def read_dispatch_validations_from_journal(
    journal: JournalStore,
    *,
    scope_keys: Sequence[tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Read exact ``model_dispatch_validations`` rows from SQLite preserving ``None`` values (04.2).

    Maps ``linked_event_id`` to the corresponding received ``model.finished(status='ok')`` event ID
    (matching the ``O-04`` / ``scoring.py`` contract) while preserving any distinct tool/rejection
    event ID from SQLite under ``dispatch_event_id``.
    """
    from stackhand.app.journal import JournalEventRow

    scope_set = set(scope_keys) if scope_keys is not None else None
    rows_out: list[dict[str, Any]] = []
    with Session(journal.engine) as db_session:
        # Index received model.finished(status='ok') event_ids by (scope_kind, scope_id, model_call_id)
        reply_event_by_key: dict[tuple[str, str, str], str] = {}
        ev_stmt = select(JournalEventRow).where(JournalEventRow.kind == "model.finished").order_by(
            JournalEventRow.seq.asc()
        )
        for ev_row in db_session.scalars(ev_stmt).all():
            if scope_set is not None and (ev_row.scope_kind, ev_row.scope_id) not in scope_set:
                continue
            if not ev_row.model_call_id:
                continue
            raw_p = ev_row.payload
            p_dict = json.loads(raw_p) if isinstance(raw_p, str) and raw_p else (dict(raw_p) if isinstance(raw_p, Mapping) else {})
            if p_dict.get("status") == "ok":
                reply_event_by_key[(ev_row.scope_kind, ev_row.scope_id, ev_row.model_call_id)] = ev_row.event_id

        stmt = select(ModelDispatchValidationRow).order_by(
            ModelDispatchValidationRow.scope_kind.asc(),
            ModelDispatchValidationRow.scope_id.asc(),
            ModelDispatchValidationRow.ts.asc(),
            ModelDispatchValidationRow.model_call_id.asc(),
        )
        for row in db_session.scalars(stmt).all():
            if scope_set is not None and (row.scope_kind, row.scope_id) not in scope_set:
                continue
            rkey = (row.scope_kind, row.scope_id, row.model_call_id)
            reply_ev_id = reply_event_by_key.get(rkey)
            entry: dict[str, Any] = {
                "scope_kind": row.scope_kind,
                "scope_id": row.scope_id,
                "model_call_id": row.model_call_id,
                "format_valid": row.format_valid,
                "fmt_json": row.fmt_json,
                "fmt_schema": row.fmt_schema,
                "executed": row.executed,
                "first_problem": row.first_problem,
                "linked_event_id": reply_ev_id if reply_ev_id is not None else row.linked_event_id,
                "ts": row.ts,
            }
            if row.linked_event_id is not None and reply_ev_id is not None and row.linked_event_id != reply_ev_id:
                entry["dispatch_event_id"] = row.linked_event_id
            rows_out.append(entry)
    return rows_out


def _snapshot_direct_quotas(
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    role: RoleName,
) -> dict[str, Any]:
    if isinstance(state, WorkGraphState):
        return {
            **state.quotas.to_prompt_limits(),
            "delivered_final_replies": state.quotas.delivered_final_replies,
        }
    if isinstance(state, LocalAgentRunState):
        return dict(state.quotas.to_prompt_limits())
    if role == "inspector":
        return dict(state.inspector_quotas.to_prompt_limits())
    return {
        **state.curator_quotas.to_prompt_limits(),
        "shown_cards": state.curator_quotas.shown_cards,
    }


def _safe_eval_unit_ref(prefix: str, test_id: str, variant: str) -> str:
    raw = f"{prefix}:{test_id}:{variant}"
    cleaned = re.sub(r"[^A-Za-z0-9._:/-]", "_", raw).strip("._:/-")
    if not cleaned:
        cleaned = f"{prefix}:unit"
    if not cleaned[0].isalnum():
        cleaned = f"u-{cleaned}"
    return cleaned[:128]


class EvalJournalDispatchSink(JournalStoreDispatchSink):
    """Wraps ``JournalStoreDispatchSink`` with full ``OD-002`` kwargs parity and honest fixture tagging.

    - Forwards all ``OD-002`` fields (``tool_class``, ``safe_input``, ``duration_ns``,
      ``duration_reason``, ``wire_str``, ``telemetry_meta``, ``safe_output``, ``parent_context``)
      cleanly to ``JournalStoreDispatchSink``.
    - Strictly respects ``is_fixture`` and ``fixture_ref`` supplied by the dispatcher/executor
      (03.5 / ``O-03-T05``): never forces ``is_fixture=True`` on early ``invalid-param`` rejections
      or genuine non-fixture executions just because ``"." in name``.
    """

    def __init__(
        self,
        store: JournalStore,
        *,
        fixture_handle_ref: str | None = None,
        close_session_on_system_error: bool = False,
    ) -> None:
        super().__init__(store, close_session_on_system_error=close_session_on_system_error)
        self._fixture_handle_ref = fixture_handle_ref

    def on_tool_started(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        super().on_tool_started(
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            model_call_id=model_call_id,
            call_id=call_id,
            name=name,
            args=args,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            meta=meta,
            tool_class=tool_class,
            safe_input=safe_input,
            parent_context=parent_context,
        )

    def on_tool_rejected(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        reason: str,
        format_valid: bool,
        fmt_json: bool,
        fmt_schema: bool,
        name: str | None = None,
        args: Any = None,
        first_problem: Mapping[str, Any] | None = None,
        schema: Mapping[str, Any] | None = None,
        used: int | None = None,
        limit: int | None = None,
        call_id: str | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        safe_input: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        super().on_tool_rejected(
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            model_call_id=model_call_id,
            reason=reason,
            format_valid=format_valid,
            fmt_json=fmt_json,
            fmt_schema=fmt_schema,
            name=name,
            args=args,
            first_problem=first_problem,
            schema=schema,
            used=used,
            limit=limit,
            call_id=call_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            meta=meta,
            tool_class=tool_class,
            safe_input=safe_input,
            parent_context=parent_context,
        )

    def on_tool_finished(
        self,
        *,
        session_id: str,
        role: RoleName,
        turn_id: str,
        model_call_id: str,
        call_id: str,
        name: str,
        args: Mapping[str, Any],
        outcome: Literal["ok", "error"],
        result: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        meta: TurnMetadata | None = None,
        tool_class: ToolClass | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        wire_str: str | None = None,
        telemetry_meta: Mapping[str, Any] | None = None,
        safe_output: Mapping[str, Any] | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> None:
        is_early_invalid_param = (
            outcome == "error"
            and isinstance(error, Mapping)
            and error.get("code") == "invalid-param"
        ) or (
            isinstance(telemetry_meta, Mapping)
            and telemetry_meta.get("pre_execution_invalid_param") is True
        )
        effective_meta = meta
        if meta is not None:
            if is_early_invalid_param and not meta.is_fixture:
                effective_meta = replace(meta, is_fixture=False, fixture_ref=None)
            elif meta.is_fixture:
                effective_meta = replace(
                    meta,
                    is_fixture=True,
                    fixture_ref=meta.fixture_ref or self._fixture_handle_ref,
                )
            else:
                effective_meta = replace(meta, is_fixture=False, fixture_ref=None)
        super().on_tool_finished(
            session_id=session_id,
            role=role,
            turn_id=turn_id,
            model_call_id=model_call_id,
            call_id=call_id,
            name=name,
            args=args,
            outcome=outcome,
            result=result,
            error=error,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            meta=effective_meta,
            tool_class=tool_class,
            duration_ns=duration_ns,
            duration_reason=duration_reason,
            wire_str=wire_str,
            telemetry_meta=telemetry_meta,
            safe_output=safe_output,
            parent_context=parent_context,
        )


def _wire_handle_fixture_result(raw_result: Mapping[str, Any]) -> tuple[str, Literal["ok", "error"], Observation | HandleError]:
    """Validate and serialize a fixture handle return strictly via ``stackhand.handles`` wire models."""
    if "code" in raw_result:
        err = HandleError.model_validate(raw_result)
        return err.wire(), "error", err
    obs = Observation.model_validate(raw_result)
    return obs.wire(), "ok", obs


def _assert_no_eval_leakage(model_input: ModelInput) -> None:
    """Guarantee that ``expected``, ``criteria``, and A/B/C eval labels never leak into ModelInput."""
    for msg in model_input.messages:
        text = str(msg.content)
        for marker in _FORBIDDEN_MODEL_INPUT_MARKERS:
            if marker in text:
                raise ValueError(f"Eval leakage detected in ModelInput: forbidden marker {marker!r}")


def _build_local_agent_state(
    input_data: Mapping[str, Any],
    *,
    session_id: str,
    run_id: str,
    journal: JournalStore,
    fixture_ref: str,
    ts_fn: Callable[[], datetime] | None = None,
    clock_source: str | None = None,
    sli_excluded: bool = True,
) -> tuple[LocalAgentRunState, int]:
    """Construct production ``LocalAgentRunState`` and record pre-seeded handle fixtures in JournalStore."""
    server_name = str(input_data.get("server_name") or "srv-1c")
    tags = tuple(str(t) for t in (input_data.get("tags") or ("host",)))
    srv_raw = dict(input_data.get("server") or {})
    srv_raw.setdefault("server-name", server_name)
    srv_raw.setdefault("tags", list(tags))
    projection = project_local_agent_server(srv_raw)

    quotas_raw = dict(input_data.get("quotas") or {})
    read_rem = int(quotas_raw.get("read", 20))
    task = str(input_data.get("task") or "")

    history_events: list[ExecutedActionEvent] = []
    for idx, tc in enumerate(input_data.get("tool_calls") or ()):
        call_id = str(tc.get("call_id") or f"pre-call-{idx + 1}")
        handle_name = str(tc.get("handle") or tc.get("name") or "")
        args = dict(tc.get("arguments") or {})
        raw_res = tc.get("result")
        if not isinstance(raw_res, Mapping):
            raise TypeError(f"Pre-seeded tool call {call_id!r} missing result mapping")
        wire_str, outcome, _ = _wire_handle_fixture_result(raw_res)
        history_events.append(
            ExecutedActionEvent(
                call_id=call_id,
                name=handle_name,
                arguments=args,
                result_content=wire_str,
            )
        )
        # Record pre-turn fixture return in JournalStore BEFORE baseline_seq with is_fixture=True!
        journal.record_tool_finished(
            session_id,
            call_id=call_id,
            name=handle_name,
            args=args,
            outcome=outcome,
            result=json.loads(wire_str) if outcome == "ok" else None,
            error=json.loads(wire_str) if outcome == "error" else None,
            role="local",
            turn_id=f"pre-turn-{idx + 1}",
            run_id=str(tc.get("run_id") or run_id),
            server_id=server_name,
            is_fixture=True,
            fixture_ref=fixture_ref,
            wire_str=wire_str,
            ts=ts_fn() if ts_fn is not None else None,
            clock_source=clock_source,
            sli_excluded=sli_excluded,
            env="eval",
        )

    events_so_far = journal.list_events(scope_kind="session", scope_id=session_id)
    baseline_seq = events_so_far[-1].seq if events_so_far else 0

    state = LocalAgentRunState(
        thread_id=session_id,
        run_id=run_id,
        parent_call_id="eval-parent-delegate",
        server_id=server_name,
        server_tags=tags,
        prompt=task,
        server_projection=projection,
        quotas=LocalAgentQuotas(read_remaining=read_rem),
        history=history_events,
    )
    return state, baseline_seq


def _build_orchestrator_state(
    input_data: Mapping[str, Any],
    *,
    session_id: str,
    journal: JournalStore,
    fixture_ref: str,
    ts_fn: Callable[[], datetime] | None = None,
    clock_source: str | None = None,
    sli_excluded: bool = True,
) -> tuple[WorkGraphState, int]:
    """Construct production ``WorkGraphState`` from ``orchestrator`` node-isolate input fixture."""
    records_raw = list(input_data.get("records") or ())
    servers = project_orchestrator_servers(records_raw)
    quotas_raw = dict(input_data.get("quotas") or {})
    quotas = OrchestratorQuotas(
        delegate_remaining=int(quotas_raw.get("delegate", 15)),
        ask_user_remaining=int(quotas_raw.get("ask-user", 7)),
        final_reply_remaining=int(quotas_raw.get("answer-user+reject", 3)),
    )
    now_str = str(input_data.get("now") or (ts_fn().isoformat() if ts_fn is not None else datetime.now(UTC).isoformat()))
    question = str(input_data.get("question") or "")

    history: list[Any] = []
    for idx, item in enumerate(input_data.get("history") or ()):
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("kind") or item.get("action") or "")
        if kind in ("delegate", "delegate_result"):
            cid = str(item.get("call_id") or f"pre-del-{idx + 1}")
            srv = str(item.get("server_name") or item.get("server-name") or "")
            prompt = str(item.get("prompt") or item.get("task") or question or "")
            res = item.get("result")
            if kind == "delegate_result" and res is None:
                res_obj: dict[str, Any] = {
                    k: v
                    for k, v in item.items()
                    if k not in ("kind", "call_id", "server_name", "server-name", "prompt", "task")
                }
                if item.get("escalate_kind") and "kind" not in res_obj:
                    res_obj["kind"] = item["escalate_kind"]
                res = res_obj
            res_str = res if isinstance(res, str) else json.dumps(res or {}, ensure_ascii=False)
            history.append(
                ExecutedActionEvent(
                    call_id=cid,
                    name="delegate",
                    arguments={"server-name": srv, "prompt": prompt},
                    result_content=res_str,
                )
            )
            err_dict = item.get("error") if isinstance(item.get("error"), Mapping) else None
            is_infra = (
                (isinstance(res, Mapping) and (res.get("code") == "infra" or res.get("escalate_kind") == "infra"))
                or (err_dict is not None and err_dict.get("code") == "infra")
                or str(item.get("escalate_kind") or "") == "infra"
            )
            outcome: Literal["ok", "error"] = "error" if is_infra else "ok"
            err_payload = (
                dict(err_dict)
                if err_dict is not None
                else (dict(res) if (outcome == "error" and isinstance(res, Mapping)) else None)
            )
            res_payload = (
                dict(res)
                if (outcome == "ok" and isinstance(res, Mapping))
                else ({"text": res_str} if outcome == "ok" else None)
            )
            journal.record_tool_finished(
                session_id,
                call_id=cid,
                name="delegate",
                args={"server-name": srv, "prompt": prompt},
                outcome=outcome,
                result=res_payload,
                error=err_payload,
                role="orchestrator",
                turn_id=f"pre-turn-{idx + 1}",
                server_id=srv or None,
                is_fixture=True,
                fixture_ref=fixture_ref,
                wire_str=res_str,
                ts=ts_fn() if ts_fn is not None else None,
                clock_source=clock_source,
                sli_excluded=sli_excluded,
                env="eval",
            )
        elif kind == "ask-user" and "reply" in item:
            cid = str(item.get("call_id") or f"pre-ask-{idx + 1}")
            history.append(
                WaitResolutionEvent(
                    call_id=cid,
                    action_name="ask-user",
                    action_arguments={"question": str(item.get("question") or "")},
                    input_kind="reply",
                    text=str(item.get("reply") or ""),
                    received_at=str(item.get("received_at") or now_str),
                )
            )
        elif kind == "wait_resolution":
            cid = str(item.get("call_id") or f"pre-wait-{idx + 1}")
            raw_act = str(item.get("action_name") or "ask-user")
            act_name: Literal["ask-user", "QA", "confirmation"] = (
                raw_act if raw_act in ("ask-user", "QA", "confirmation") else "ask-user"
            )  # type: ignore[assignment]
            raw_ik = str(item.get("input_kind") or "reply")
            ik: Literal["reply", "remark"] = "remark" if raw_ik == "remark" else "reply"
            act_args = (
                dict(item.get("action_arguments"))
                if isinstance(item.get("action_arguments"), Mapping)
                else {"question": str(item.get("question") or "Уточните, пожалуйста.")}
            )
            history.append(
                WaitResolutionEvent(
                    call_id=cid,
                    action_name=act_name,
                    action_arguments=act_args,
                    input_kind=ik,
                    text=str(item.get("text") or item.get("reply") or ""),
                    received_at=str(item.get("received_at") or now_str),
                )
            )
        elif kind == "user_context":
            cid = str(item.get("call_id") or f"pre-ctx-{idx + 1}")
            history.append(
                WaitResolutionEvent(
                    call_id=cid,
                    action_name="ask-user",
                    action_arguments={"question": "Уточните детали запроса."},
                    input_kind="reply",
                    text=str(item.get("text") or ""),
                    received_at=str(item.get("received_at") or now_str),
                )
            )
        elif kind in ("answer-user", "reject"):
            history.append(
                DeliveredReplyEvent(
                    action_name=kind,  # type: ignore[arg-type]
                    text=str(item.get("text") or ""),
                )
            )

    events_so_far = journal.list_events(scope_kind="session", scope_id=session_id)
    baseline_seq = events_so_far[-1].seq if events_so_far else 0

    state = WorkGraphState(
        thread_id=session_id,
        initial_prompt=question,
        initial_prompt_received_at=now_str,
        servers=servers,
        quotas=quotas,
        history=history,
    )
    return state, baseline_seq


def _build_inspector_state(
    input_data: Mapping[str, Any],
    *,
    session_id: str,
    journal: JournalStore,
    fixture_ref: str,
    ts_fn: Callable[[], datetime] | None = None,
    clock_source: str | None = None,
    sli_excluded: bool = True,
) -> tuple[AddGraphState, int]:
    """Construct production ``AddGraphState(active_role='inspector')`` from inspector input fixture."""
    form_raw = dict(input_data.get("form") or {})
    form_raw.setdefault("ip", "10.0.1.12")
    form_raw.setdefault("user", "evalbot")
    form_raw.setdefault("description", "Сервер для осмотра")
    form_proj = project_inspector_form(form_raw)
    quotas_raw = dict(input_data.get("quotas") or {})
    quotas = InspectorQuotas(
        read_remaining=int(quotas_raw.get("read", 40)),
        ask_user_remaining=int(quotas_raw.get("ask-user", 10)),
    )

    history: list[Any] = []
    for idx, tc in enumerate(input_data.get("tool_calls") or ()):
        cid = str(tc.get("call_id") or f"pre-insp-{idx + 1}")
        hname = str(tc.get("handle") or tc.get("name") or "")
        args = dict(tc.get("arguments") or {})
        raw_res = tc.get("result")
        if not isinstance(raw_res, Mapping):
            continue
        wire_str, outcome, _ = _wire_handle_fixture_result(raw_res)
        history.append(
            ExecutedActionEvent(call_id=cid, name=hname, arguments=args, result_content=wire_str)
        )
        journal.record_tool_finished(
            session_id,
            call_id=cid,
            name=hname,
            args=args,
            outcome=outcome,
            result=json.loads(wire_str) if outcome == "ok" else None,
            error=json.loads(wire_str) if outcome == "error" else None,
            role="inspector",
            turn_id=f"pre-turn-{idx + 1}",
            is_fixture=True,
            fixture_ref=fixture_ref,
            wire_str=wire_str,
            ts=ts_fn() if ts_fn is not None else None,
            clock_source=clock_source,
            sli_excluded=sli_excluded,
            env="eval",
        )

    now_str = str(input_data.get("now") or (ts_fn().isoformat() if ts_fn is not None else datetime.now(UTC).isoformat()))
    for idx, item in enumerate(input_data.get("history") or ()):
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("kind") or item.get("action") or "")
        if kind == "wait_resolution":
            cid = str(item.get("call_id") or f"pre-insp-wait-{idx + 1}")
            act_args = (
                dict(item.get("action_arguments"))
                if isinstance(item.get("action_arguments"), Mapping)
                else {"question": str(item.get("question") or "Уточните, пожалуйста, данные по серверу.")}
            )
            history.append(
                WaitResolutionEvent(
                    call_id=cid,
                    action_name="ask-user",
                    action_arguments=act_args,
                    input_kind="reply",
                    text=str(item.get("text") or item.get("reply") or ""),
                    received_at=str(item.get("received_at") or now_str),
                )
            )

    events_so_far = journal.list_events(scope_kind="session", scope_id=session_id)
    baseline_seq = events_so_far[-1].seq if events_so_far else 0

    state = AddGraphState(
        thread_id=session_id,
        preflight_status="admitted",
        admitted_form=form_proj,
        checklist="Проверить хост, сервисы, порты, тома, cron и пути из описания формы.",
        active_role="inspector",
        inspector_quotas=quotas,
        inspector_history=history,
    )
    return state, baseline_seq


def _build_curator_state(
    input_data: Mapping[str, Any],
    *,
    session_id: str,
    journal: JournalStore,
    ts_fn: Callable[[], datetime] | None = None,
) -> tuple[AddGraphState, int]:
    """Construct production ``AddGraphState(active_role='curator')`` from curator input fixture."""
    art_raw = dict(input_data.get("artifact") or {})
    art_raw.setdefault("tags", ["host"])
    art_raw.setdefault("full-desc", "Описание сервера")
    art_raw.setdefault("tags-full-desc", {t: f"Данные {t}" for t in art_raw["tags"]})
    artifact = project_inspector_artifact(art_raw)
    others = project_curator_others(list(input_data.get("others") or ()))
    quotas_raw = dict(input_data.get("quotas") or {})
    quotas = CuratorQuotas(
        qa_remaining=int(quotas_raw.get("QA", 5)),
        confirmation_remaining=int(quotas_raw.get("confirmation", 3)),
    )
    branch = str(input_data.get("branch") or "initial")
    if branch not in ("initial", "after_third_card_remark"):
        branch = "initial"

    now_str = str(input_data.get("now") or (ts_fn().isoformat() if ts_fn is not None else datetime.now(UTC).isoformat()))
    curator_history: list[Any] = []
    for idx, item in enumerate(input_data.get("history") or ()):
        if not isinstance(item, Mapping):
            continue
        kind = str(item.get("kind") or item.get("action") or "")
        if kind == "wait_resolution":
            cid = str(item.get("call_id") or f"pre-cur-wait-{idx + 1}")
            raw_act = str(item.get("action_name") or "QA")
            act_name: Literal["ask-user", "QA", "confirmation"] = (
                raw_act if raw_act in ("ask-user", "QA", "confirmation") else "QA"
            )  # type: ignore[assignment]
            raw_ik = str(item.get("input_kind") or ("remark" if act_name == "confirmation" else "reply"))
            ik: Literal["reply", "remark"] = "remark" if raw_ik == "remark" else "reply"
            act_args = (
                dict(item.get("action_arguments"))
                if isinstance(item.get("action_arguments"), Mapping)
                else (
                    {"question": str(item.get("question") or "Уточните, пожалуйста, детали сервера.")}
                    if act_name == "QA"
                    else {}
                )
            )
            curator_history.append(
                WaitResolutionEvent(
                    call_id=cid,
                    action_name=act_name,
                    action_arguments=act_args,
                    input_kind=ik,
                    text=str(item.get("text") or item.get("reply") or ""),
                    received_at=str(item.get("received_at") or now_str),
                )
            )

    events_so_far = journal.list_events(scope_kind="session", scope_id=session_id)
    baseline_seq = events_so_far[-1].seq if events_so_far else 0

    state = AddGraphState(
        thread_id=session_id,
        preflight_status="admitted",
        admitted_form=project_inspector_form(
            {"ip": "10.0.1.12", "user": "evalbot", "description": "Форма добавления"}
        ),
        active_role="curator",
        artifact=artifact,
        others=others,
        curator_branch=branch,  # type: ignore[arg-type]
        curator_quotas=quotas,
        curator_history=curator_history,
    )
    return state, baseline_seq


def _make_fixture_handle_executor(
    input_data: Mapping[str, Any],
    *,
    reference_now: str,
    fixture_ref: str | None = None,
    on_override_called: Callable[[str, Mapping[str, Any]], None] | None = None,
) -> Callable[[Any], HandleExecutionOutput]:
    """Build a strictly isolated handle executor returning ``HandleExecutionOutput`` with ZERO SSH.

    Per ``O-03`` (03.5 / ``O-03-T05``):
    - Runs REAL ``stackhand.handles`` semantic validation FIRST.
    - Early ``invalid-param`` rejections NEVER invoke fixture overrides (0 override calls!) and
      explicitly return ``is_fixture=False, fixture_ref=None`` with ``build_validation_error_meta``.
    - Genuine fixture responses explicitly return ``is_fixture=True, fixture_ref=fixture_ref``.
    """
    fixtures_by_handle: dict[str, list[tuple[dict[str, Any] | None, Mapping[str, Any]]]] = defaultdict(list)

    raw_hf = input_data.get("handle_fixtures")
    if isinstance(raw_hf, Mapping):
        for h, res in raw_hf.items():
            if isinstance(h, str) and isinstance(res, Mapping):
                fixtures_by_handle[h].append((None, res))
    elif isinstance(raw_hf, list):
        for entry in raw_hf:
            if not isinstance(entry, Mapping):
                continue
            h = entry.get("handle") or entry.get("name")
            res = entry.get("result")
            fargs = entry.get("arguments")
            if isinstance(h, str) and isinstance(res, Mapping):
                fixtures_by_handle[h].append((dict(fargs) if isinstance(fargs, Mapping) else None, res))

    # Also index any pre-seeded tool_calls by handle name as fallback fixture payloads
    for tc in input_data.get("tool_calls") or ():
        if not isinstance(tc, Mapping):
            continue
        h = tc.get("handle") or tc.get("name")
        res = tc.get("result")
        fargs = tc.get("arguments")
        if isinstance(h, str) and isinstance(res, Mapping) and h not in fixtures_by_handle:
            fixtures_by_handle[h].append((dict(fargs) if isinstance(fargs, Mapping) else None, res))

    def _exec(req: Any) -> HandleExecutionOutput:
        hname = str(req.name)
        args = dict(req.arguments)
        # Validate arguments through REAL stackhand.handles semantic validation BEFORE any fixture override!
        if hname in HANDLES_BY_NAME:
            spec = get_handle(hname)
            parsed = spec.arguments.model_validate(args)
            sem_err = validate_handle_arguments(hname, parsed)
            if sem_err is not None:
                err_meta = build_validation_error_meta(hname, args, sem_err)
                return HandleExecutionOutput(
                    result=sem_err,
                    is_fixture=False,
                    fixture_ref=None,
                    telemetry_meta=err_meta.to_safe_dict(),
                )

        if on_override_called is not None:
            on_override_called(hname, args)

        candidates = fixtures_by_handle.get(hname) or []
        raw: Mapping[str, Any] | None = None
        for fargs, fres in candidates:
            if fargs is not None and fargs == args:
                raw = fres
                break
        if raw is None and candidates:
            raw = candidates[0][1]
        if isinstance(raw, Mapping):
            _, _, typed = _wire_handle_fixture_result(raw)
            return HandleExecutionOutput(
                result=typed,
                is_fixture=True,
                fixture_ref=fixture_ref,
                telemetry_meta=extract_telemetry_meta_dict(typed),
            )

        # Safe valid default Observation matching handle kind (A -> period, B -> observed_at)
        if hname in HANDLES_BY_NAME and get_handle(hname).kind == "A":
            win = args.get("window")
            if isinstance(win, Mapping) and "start" in win and "end" in win:
                period = {"start": win["start"], "end": win["end"]}
            else:
                period = {"start": "2026-10-26T10:00:00+03:00", "end": reference_now}
            obs_a = Observation.model_validate(
                {"data": [], "period": period, "warnings": [], "truncated": False}
            )
            return HandleExecutionOutput(
                result=obs_a,
                is_fixture=True,
                fixture_ref=fixture_ref,
                telemetry_meta=extract_telemetry_meta_dict(obs_a),
            )
        obs_b = Observation.model_validate(
            {"data": [], "observed_at": reference_now, "warnings": [], "truncated": False}
        )
        return HandleExecutionOutput(
            result=obs_b,
            is_fixture=True,
            fixture_ref=fixture_ref,
            telemetry_meta=extract_telemetry_meta_dict(obs_b),
        )

    return _exec


@dataclass
class NodeIsolateRunResult:
    """Observed artifacts, journal events, format scores, and RB/judge checks from one node-isolate run."""

    test_id: str
    test_hash: str | None
    variant: str
    repeat: int
    seed: int
    role: str
    session_id: str
    baseline_seq: int
    model_inputs: list[ModelInput]
    decisions: list[DispatchDecision]
    prior_events: list[NormalizedEvent]
    new_events: list[NormalizedEvent]
    completeness: JournalCompleteness
    format_report: FormatScoreReport
    rb_results: dict[str, CheckResult]
    judge_results: dict[str, JudgeVerdict]
    observations: list[MetricObservation]
    diagnostics: list[dict[str, Any]]
    is_fixture_sources: list[str]
    request_id: str | None = None
    trace_id: str | None = None
    model_dispatch_validations: list[dict[str, Any]] = field(default_factory=list)
    replay_bundle_path: str | None = None
    replay_bundle_inventory_sha256: str | None = None


def _model_config_to_sampling_params(cfg: ModelConfig) -> dict[str, Any]:
    """Serialize ``ModelConfig`` generation/sampling parameters for strict v2 replay ``manifest.json``."""
    params: dict[str, Any] = {
        "seed": cfg.seed,
        "temperature": cfg.temperature,
        "top_p": cfg.top_p,
        "top_k": cfg.top_k,
        "num_ctx": cfg.num_ctx,
        "num_predict": cfg.num_predict,
        "think": cfg.think,
        "truncate": cfg.truncate,
    }
    repeat_penalty = getattr(cfg, "repeat_penalty", None)
    if repeat_penalty is not None:
        params["repeat_penalty"] = repeat_penalty
    return params


def _manifest_has_sampling_params(manifest: Mapping[str, Any]) -> bool:
    for src in (manifest, manifest.get("model"), manifest.get("build")):
        if isinstance(src, Mapping) and (
            src.get("sampling_params") is not None or src.get("parameters") is not None
        ):
            return True
    return False


async def run_node_isolate_variant(
    *,
    pkg: LoadedPackage,
    variant: LoadedVariant,
    repeat: int,
    attempt_client: AttemptClient,
    context_gate: ContextGateProtocol,
    role_prompts: Mapping[str, str],
    role_prompt_hashes: Mapping[str, str],
    build_identity: RunBuildIdentity | None = None,
    judge_client: JudgeClientProtocol | None = None,
    is_scripted_model: bool = False,
    scripted_fixture_ref: str | None = None,
    max_steps: int = 8,
    journal_store: JournalStore | None = None,
    gpu_sampler: Any | None = None,
    parent_context: TelemetryParentContext | None = None,
    eval_unit_ref: str | None = None,
    utc_now: Callable[[], datetime] | None = None,
    id_generator: Callable[[str], str] | None = None,
    clock_source: str = "scenario_clock",
    turn_sink: RoleTurnEventSink | None = None,
    handle_executor_override: Callable[[Any], Any] | None = None,
    on_handle_override_called: Callable[[str, Mapping[str, Any]], None] | None = None,
    gpu_rate_usd_per_hour: float | None = None,
    gpu_rate_source: str | None = None,
    bundle_export_dir: Path | None = None,
    bundle_manifest_extra: Mapping[str, Any] | None = None,
    session_id_override: str | None = None,
    run_id_override: str | None = None,
    request_id_override: str | None = None,
) -> NodeIsolateRunResult:
    """Execute one ``node-isolate`` variant through production Group A/H/I/U boundaries (``F03-T03``, ``O-01-T09``, ``O-02-T13``)."""
    test_id = pkg.test_id
    effective_hash = pkg.expected_test_hash or pkg.computed_test_hash
    seed = compute_seed(test_id, repeat)
    role = str(pkg.role or "local")

    clock_fn = utc_now if utc_now is not None else (lambda: datetime.now(UTC))

    def _next_id(prefix: str, hex_len: int = 12) -> str:
        if id_generator is not None:
            return id_generator(prefix)
        return f"{prefix}-{uuid4().hex[:hex_len]}"

    session_id = session_id_override or _next_id("eval", 12)
    run_id = run_id_override or _next_id("run", 8)

    if journal_store is None:
        engine = create_sqlite_engine("sqlite:///:memory:")
        create_schema(engine)
        journal_store = JournalStore(engine, env="eval")

    mode = "add" if role in ("inspector", "curator") else "work"
    journal_store.open_session(
        session_id,
        mode=mode,
        ts=clock_fn(),
        clock_source=clock_source,
        sli_excluded=True,
        env="eval",
    )

    input_data = dict(variant.input_data or {})
    fixture_ref = f"{test_id}:{variant.variant}:{variant.input_path or 'input.json'}"
    reference_now = str(input_data.get("now") or "2026-10-27T10:00:00+03:00")
    resolved_eval_unit_ref = eval_unit_ref or _safe_eval_unit_ref("node-isolate", test_id, variant.variant)

    state: WorkGraphState | LocalAgentRunState | AddGraphState
    if role == "local":
        state, baseline_seq = _build_local_agent_state(
            input_data,
            session_id=session_id,
            run_id=run_id,
            journal=journal_store,
            fixture_ref=fixture_ref,
            ts_fn=clock_fn,
            clock_source=clock_source,
            sli_excluded=True,
        )
    elif role == "orchestrator":
        state, baseline_seq = _build_orchestrator_state(
            input_data,
            session_id=session_id,
            journal=journal_store,
            fixture_ref=fixture_ref,
            ts_fn=clock_fn,
            clock_source=clock_source,
            sli_excluded=True,
        )
    elif role == "inspector":
        state, baseline_seq = _build_inspector_state(
            input_data,
            session_id=session_id,
            journal=journal_store,
            fixture_ref=fixture_ref,
            ts_fn=clock_fn,
            clock_source=clock_source,
            sli_excluded=True,
        )
    elif role == "curator":
        state, baseline_seq = _build_curator_state(
            input_data,
            session_id=session_id,
            journal=journal_store,
            ts_fn=clock_fn,
        )
    else:
        raise ValueError(f"Unsupported node-isolate role: {role!r}")

    prompt_text = (
        role_prompts.get(role)
        or (role_prompts.get("local_agent") if role == "local" else None)
        or f"Role instruction for {role}"
    )
    prompt_hash = (
        role_prompt_hashes.get(role)
        or (role_prompt_hashes.get("local_agent") if role == "local" else None)
        or hash_prompt_instruction(prompt_text)
    )

    budget = SessionCallBudget.for_mode("add" if mode == "add" else "work")
    turn_observer = JournalStoreTurnObserver(
        journal_store,
        gpu_rate_usd_per_hour=gpu_rate_usd_per_hour,
        gpu_rate_source=gpu_rate_source,
    )
    turn_runner_kwargs: dict[str, Any] = {
        "build_identity": build_identity,
        "admission": budget,
        "observer": turn_observer,
        "utc_now": clock_fn,
    }
    tr_params = inspect.signature(TurnRunner.__init__).parameters
    if gpu_sampler is not None and "gpu_sampler" in tr_params:
        turn_runner_kwargs["gpu_sampler"] = gpu_sampler
    if gpu_rate_usd_per_hour is not None and "gpu_rate_usd_per_hour" in tr_params:
        turn_runner_kwargs["gpu_rate_usd_per_hour"] = gpu_rate_usd_per_hour
    if gpu_rate_source is not None and "gpu_rate_source" in tr_params:
        turn_runner_kwargs["gpu_rate_source"] = gpu_rate_source
    turn_runner = TurnRunner(
        attempt_client,
        context_gate,
        **turn_runner_kwargs,
    )
    dispatch_sink = EvalJournalDispatchSink(
        journal_store,
        fixture_handle_ref=fixture_ref,
    )
    effective_turn_sink = compose_turn_event_sinks(
        make_journal_turn_event_sink(journal_store),
        turn_sink,
    )
    handle_executor = (
        handle_executor_override
        if handle_executor_override is not None
        else _make_fixture_handle_executor(
            input_data,
            reference_now=reference_now,
            fixture_ref=fixture_ref,
            on_override_called=on_handle_override_called,
        )
    )
    handle_catalog_fn = lambda r, tags: available("local" if r == "local_agent" else r, list(tags))

    model_inputs: list[ModelInput] = []
    decisions: list[DispatchDecision] = []
    eff_max_steps = max(max_steps, 25) if role == "inspector" else max_steps

    observed_request_id: str | None = parent_context.request_id if parent_context is not None else None
    observed_trace_id: str | None = parent_context.trace_id if parent_context is not None else None

    req_cm: Any
    if parent_context is None:
        req_cm = journal_store.open_technical_request(
            scope_kind="session",
            scope_id=session_id,
            request_kind="eval_node_isolate",
            eval_unit_ref=resolved_eval_unit_ref,
            repeat_no=repeat,
            request_id=request_id_override or (id_generator("req") if id_generator is not None else None),
            ts=clock_fn(),
            clock_source=clock_source,
            env="eval",
        )
    else:
        req_cm = contextlib.nullcontext(None)

    with req_cm as tech_req:
        if tech_req is not None:
            active_parent_context: TelemetryParentContext | None = tech_req.telemetry_parent
            observed_request_id = tech_req.request_id
            observed_trace_id = tech_req.trace_id
        else:
            active_parent_context = parent_context

        observed_close_reason: str | None = None
        for step_idx in range(1, eff_max_steps + 1):
            # Open-session guard BEFORE begin_role_turn (02.1)
            if isinstance(state, (WorkGraphState, AddGraphState)) and state.closed_reason is not None:
                observed_close_reason = state.closed_reason
                break

            turn_id = f"turn-{step_idx}"
            mc_id = _next_id(f"mc-{step_idx}", 8)

            turn_handle: RoleTurnHandle = begin_role_turn(
                state=state,
                session_id=session_id,
                turn_id=turn_id,
                model_call_id=mc_id,
                journal=journal_store,
                turn_sink=turn_sink,
                parent_context=active_parent_context,
                utc_now=clock_fn,
            )
            with turn_handle:
                # Assemble ModelInput via REAL production Group A context assembly!
                if role == "local":
                    assert isinstance(state, LocalAgentRunState)
                    minput = assemble_local_agent_input(
                        state,
                        instruction=prompt_text,
                        handle_catalog=handle_catalog_fn,
                    )
                    turn_role: RoleName = "local_agent"
                    server_id: str | None = state.server_id
                elif role == "orchestrator":
                    assert isinstance(state, WorkGraphState)
                    minput = assemble_orchestrator_input(state, instruction=prompt_text)
                    turn_role = "orchestrator"
                    server_id = None
                elif role == "inspector":
                    assert isinstance(state, AddGraphState)
                    minput = assemble_inspector_input(
                        state,
                        instruction=prompt_text,
                        handle_catalog=handle_catalog_fn,
                    )
                    turn_role = "inspector"
                    server_id = None
                else:
                    assert isinstance(state, AddGraphState)
                    minput = assemble_curator_input(state, instruction=prompt_text)
                    turn_role = "curator"
                    server_id = None

                _assert_no_eval_leakage(minput)
                model_inputs.append(minput)
                turn_handle.record_state_reads_for_state(state)
                before_quotas = _snapshot_direct_quotas(state, turn_role)

                tctx = TurnContext(
                    session_id=session_id,
                    role=turn_role,
                    turn_id=turn_id,
                    model_call_id=mc_id,
                    prompt_hash=prompt_hash,
                    expected_tool=True,
                    run_id=run_id if role == "local" else None,
                    server_id=server_id,
                    env="eval",
                    is_fixture=is_scripted_model,
                    fixture_ref=scripted_fixture_ref if is_scripted_model else None,
                    trace_id=None,
                    span_id=None,
                )

                outcome = await turn_runner.run_turn(minput, context=tctx)
                meta = TurnMetadata(
                    session_id=session_id,
                    turn_id=turn_id,
                    model_call_id=mc_id,
                    run_id=run_id if role == "local" else None,
                    server_id=server_id,
                    ts=clock_fn(),
                    is_fixture=False,
                    fixture_ref=None,
                    trace_id=None,
                    span_id=None,
                    parent_context=turn_handle.child_parent_context,
                )

                def _orch_isolate_delegate_executor(req: Any) -> dict[str, Any]:
                    return {
                        "status": "isolated_delegate_accepted",
                        "server-name": req.arguments.get("server-name"),
                        "prompt": req.arguments.get("prompt"),
                    }

                role_executor = (
                    handle_executor
                    if role in ("local", "inspector")
                    else (_orch_isolate_delegate_executor if role == "orchestrator" else None)
                )

                decision = await adispatch_turn(
                    outcome,
                    state=state,
                    tools=minput.tools,
                    executor=role_executor,
                    servers=state.servers if isinstance(state, WorkGraphState) else None,
                    artifact=state.artifact if isinstance(state, AddGraphState) else None,
                    event_sink=dispatch_sink,
                    meta=meta,
                    turn_sink=effective_turn_sink,
                )
                decisions.append(decision)

                after_quotas = _snapshot_direct_quotas(state, turn_role)
                if after_quotas != before_quotas:
                    turn_handle.record_state_write(
                        field_name="quotas",
                        phase="applied",
                        call_id=decision.call_id,
                        before_safe=before_quotas,
                        after_safe=after_quotas,
                    )
                if decision.close_reason is not None:
                    observed_close_reason = decision.close_reason
                    turn_handle.record_state_write(
                        field_name="closed_reason",
                        phase="applied",
                        call_id=decision.call_id,
                        after_safe={"closed_reason": decision.close_reason},
                        close_reason=decision.close_reason,
                    )
                turn_outcome = (
                    "ok"
                    if decision.executed
                    else ("rejected" if not decision.format_valid else decision.kind)
                )
                first_problem_dict = (
                    decision.problem.to_journal_first_problem()
                    if decision.problem is not None
                    else None
                )
                first_problem_path = (
                    str(first_problem_dict["path"])
                    if isinstance(first_problem_dict, Mapping) and isinstance(first_problem_dict.get("path"), str)
                    else None
                )
                turn_handle.finish(
                    outcome=turn_outcome,
                    model_call_id=mc_id,
                    call_id=decision.call_id,
                    action_name=decision.action_name,
                    close_reason=decision.close_reason,
                    first_problem=first_problem_dict,
                    first_problem_path=first_problem_path,
                )

            # Stop node-isolate loop once node reaches a terminal/wait/delegate/handoff/close decision
            if decision.kind in ("finish_run", "wait", "delegate", "handoff", "close") or (
                role == "orchestrator" and decision.action_name == "delegate" and decision.executed
            ):
                break

        if tech_req is not None:
            req_outcome: str = "closed" if observed_close_reason is not None else "completed"
            journal_store.finish_request(
                tech_req.request_id,
                outcome=req_outcome,
                close_reason=observed_close_reason,
                ts=clock_fn(),
                clock_source=clock_source,
            )

    # Extract ordered events & completeness proof
    all_events = normalize_journal_events(journal_store, scope_kind="session", scope_id=session_id)
    prior_events = [e for e in all_events if e.seq <= baseline_seq]
    new_events = [e for e in all_events if e.seq > baseline_seq]
    dispatch_validations = read_dispatch_validations_from_journal(
        journal_store,
        scope_keys=[("session", session_id)],
    )
    completeness = JournalCompleteness(
        complete=True,
        scope_kind="session",
        scope_id=session_id,
        start_seq=all_events[0].seq if all_events else None,
        end_seq=all_events[-1].seq if all_events else None,
        terminal_event_kind=new_events[-1].kind if new_events else None,
    )

    # Independent format scoring on NEW candidate events
    fmt_report = score_format_events(new_events, mode="node-isolate")

    # Evaluate metrics (preserving incomplete status when ONLY expected fixture is missing!)
    rb_results: dict[str, CheckResult] = {}
    judge_results: dict[str, JudgeVerdict] = {}
    observations: list[MetricObservation] = []
    diags: list[dict[str, Any]] = [asdict(d) for d in variant.diagnostics]

    eval_status_map = {ev.check_name: ev for ev in variant.evaluations}

    for mname in variant.metrics:
        ev_stat = eval_status_map.get(mname)
        if ev_stat is not None and ev_stat.status == "incomplete":
            # Missing expected fixture ONLY -> incomplete with model_error=False, keep denominator!
            cr = CheckResult(
                metric=mname,
                status="incomplete",
                reason=ev_stat.reason or "missing_expected_fixture",
                model_error=False,
            )
            rb_results[mname] = cr
            observations.append(
                MetricObservation(
                    test_id=test_id,
                    test_hash=effective_hash,
                    variant=variant.variant,
                    repeat=repeat,
                    metric=mname,
                    status="incomplete",
                    reason=cr.reason,
                    kind="node-isolate",
                )
            )
            continue

        mdata = variant.metric_data.get(mname) or {}
        if mname.startswith("judge-"):
            if judge_client is None:
                observations.append(
                    MetricObservation(
                        test_id=test_id,
                        test_hash=effective_hash,
                        variant=variant.variant,
                        repeat=repeat,
                        metric=mname,
                        status="incomplete",
                        reason="judge_not_configured",
                        kind="node-isolate",
                    )
                )
                continue
            cand_text = _extract_candidate_text_for_judge(new_events, role=role)
            if cand_text is None:
                observations.append(
                    MetricObservation(
                        test_id=test_id,
                        test_hash=effective_hash,
                        variant=variant.variant,
                        repeat=repeat,
                        metric=mname,
                        status="fail",
                        reason="missing_candidate_reply_for_judge",
                        kind="node-isolate",
                    )
                )
                continue
            criteria = mdata.get("criteria") or ALL_RUBRICS.get(mname, {})
            passport_servers = (
                input_data.get("available_servers")
                or input_data.get("servers")
                or input_data.get("records")
                or ([input_data["server"]] if isinstance(input_data.get("server"), Mapping) and input_data["server"] else None)
            )
            merged_tool_calls = merge_node_isolate_tool_calls(
                input_data.get("tool_calls"),
                new_events,
                include_delegate=True,
            )
            executed_delegate: dict[str, Any] | None = None
            for tc_item in merged_tool_calls:
                if tc_item.get("tool") == "delegate":
                    tc_args = tc_item.get("arguments") if isinstance(tc_item.get("arguments"), Mapping) else {}
                    executed_delegate = {
                        "tool": "delegate",
                        "server-name": tc_args.get("server-name"),
                        "prompt": tc_args.get("prompt"),
                    }
            selected_server_rec: dict[str, Any] = _sanitize_judge_evidence_value(dict(input_data.get("server") or {}))
            if mname == "judge-orch-task" and executed_delegate is not None and not selected_server_rec:
                chosen_srv = str(executed_delegate.get("server-name") or "")
                if chosen_srv:
                    for srec in input_data.get("records") or ():
                        if isinstance(srec, Mapping) and str(srec.get("server-name") or srec.get("server_name") or "") == chosen_srv:
                            selected_server_rec = _sanitize_judge_evidence_value(
                                {
                                    "server-name": srec.get("server-name") or srec.get("server_name"),
                                    "ip": srec.get("ip"),
                                    "tags": list(srec.get("tags") or ()),
                                    "short-desc": srec.get("short-desc") or srec.get("short_desc"),
                                    "tags-short-desc": dict(srec.get("tags-short-desc") or srec.get("tags_short_desc") or {}),
                                }
                            )
                            break
            evidence_payload: dict[str, Any] = {
                "tool_calls": merged_tool_calls,
                "records": _sanitize_judge_evidence_value(input_data.get("records") or []),
                "server": selected_server_rec,
                "facts": _sanitize_judge_evidence_value(mdata),
            }
            if mname == "judge-orch-task" and executed_delegate is not None:
                evidence_payload["executed_delegate"] = executed_delegate
            sys_p, user_j = build_judge_messages(
                state_and_input=str(mdata.get("state_and_input") or input_data.get("task") or input_data.get("question") or ""),
                goal=str(mdata.get("goal") or f"Реплика роли {role}"),
                assignment=str(mdata.get("assignment") or ""),
                rubric=mname,
                criteria=criteria,
                request=input_data.get("task") or input_data.get("question") or input_data.get("form") or "",
                evidence=evidence_payload,
                candidate=cand_text,
                available_servers=passport_servers if mname == "judge-orch-report" else None,
            )
            verdict = judge_client.evaluate(
                rubric=mname,
                system_prompt=sys_p,
                user_json=user_j,
                expected_criteria=criteria,
            )
            judge_results[mname] = verdict
            slice_key = None
            if mname == "judge-local-error":
                slice_key = local_error_group_key(
                    str(mdata.get("handle") or "unknown"),
                    str(mdata.get("error_code") or "infra"),
                    mdata.get("infra_subcode"),
                )
            observations.append(
                MetricObservation(
                    test_id=test_id,
                    test_hash=effective_hash,
                    variant=variant.variant,
                    repeat=repeat,
                    metric=mname,
                    status=verdict.status,
                    reason=verdict.reason,
                    kind="node-isolate",
                    slice_key=slice_key,
                )
            )
        else:
            cr = evaluate_rb_metric(
                metric=mname,
                events=new_events,
                spec=mdata,
                prior_events=prior_events,
                completeness=completeness,
                reference_now=reference_now,
            )
            rb_results[mname] = cr
            observations.append(
                MetricObservation(
                    test_id=test_id,
                    test_hash=effective_hash,
                    variant=variant.variant,
                    repeat=repeat,
                    metric=mname,
                    status=cr.status,
                    reason=cr.reason,
                    kind="node-isolate",
                    slice_key=cr.slice_key,
                )
            )

    bundle_path_str: str | None = None
    bundle_inv_sha256: str | None = None
    if bundle_export_dir is not None:
        from stackhand.eval.replay import export_strict_v2_replay_bundle_from_journal

        extra_manifest = dict(bundle_manifest_extra or {})
        extra_manifest.setdefault("role_prompt_hashes", dict(role_prompt_hashes))
        client_cfg = getattr(attempt_client, "config", None)
        if extra_manifest.get("seed") is None:
            extra_manifest["seed"] = client_cfg.seed if isinstance(client_cfg, ModelConfig) else seed
        if isinstance(client_cfg, ModelConfig) and not (
            isinstance(extra_manifest.get("model_tag"), str) and extra_manifest["model_tag"].strip()
        ):
            extra_manifest["model_tag"] = client_cfg.model
        if build_identity is not None:
            extra_manifest.setdefault("model_tag", build_identity.model_tag)
            extra_manifest.setdefault("model_hash", build_identity.model_hash)
            extra_manifest.setdefault("runtime_tag_digest", build_identity.runtime_tag_digest)
            extra_manifest.setdefault("build_hash", build_identity.build_hash)
            if not _manifest_has_sampling_params(extra_manifest):
                build_params = dict(build_identity.parameters)
                if extra_manifest.get("seed") is not None:
                    build_params["seed"] = extra_manifest["seed"]
                extra_manifest["parameters"] = build_params
        elif isinstance(client_cfg, ModelConfig) and not _manifest_has_sampling_params(extra_manifest):
            extra_manifest["sampling_params"] = _model_config_to_sampling_params(client_cfg)
        export_res = export_strict_v2_replay_bundle_from_journal(
            journal_store,
            output_dir=bundle_export_dir,
            scope_keys=[("session", session_id)],
            bundle_id=f"ni-{test_id.replace('/', '_')}-{variant.variant}-r{repeat}",
            manifest_extra=extra_manifest,
            direct_entry_snapshot={
                "entry_kind": "eval_node_isolate",
                "test_id": test_id,
                "variant": variant.variant,
                "repeat": repeat,
                "role": role,
                "session_id": session_id,
                "run_id": run_id,
                "baseline_seq": baseline_seq,
                "request_id": observed_request_id,
                "trace_id": observed_trace_id,
                "eval_unit_ref": resolved_eval_unit_ref,
                "input_data": dict(input_data),
                "prompt_text": prompt_text,
                "prompt_hash": prompt_hash,
                "fixture_ref": fixture_ref,
                "reference_now": reference_now,
            },
        )
        bundle_path_str = str(bundle_export_dir)
        bundle_inv_sha256 = export_res.write_result.inventory_sha256

    fixture_sources = sorted({e.fixture_ref for e in all_events if e.is_fixture and e.fixture_ref})
    return NodeIsolateRunResult(
        test_id=test_id,
        test_hash=effective_hash,
        variant=variant.variant,
        repeat=repeat,
        seed=seed,
        role=role,
        session_id=session_id,
        baseline_seq=baseline_seq,
        model_inputs=model_inputs,
        decisions=decisions,
        prior_events=prior_events,
        new_events=new_events,
        completeness=completeness,
        format_report=fmt_report,
        rb_results=rb_results,
        judge_results=judge_results,
        observations=observations,
        diagnostics=diags,
        is_fixture_sources=fixture_sources,
        request_id=observed_request_id,
        trace_id=observed_trace_id,
        model_dispatch_validations=dispatch_validations,
        replay_bundle_path=bundle_path_str,
        replay_bundle_inventory_sha256=bundle_inv_sha256,
    )


def _extract_candidate_text_for_judge(events: Sequence[NormalizedEvent], *, role: str) -> Any | None:
    """Extract the actual candidate reply/field produced by the role in new events."""
    executed = [e for e in events if e.kind == "tool.finished"]
    for ev in reversed(executed):
        name = str(ev.payload.get("name") or "")
        args = ev.payload.get("args") or {}
        if role == "local" and name in ("answer", "escalate"):
            return args.get("text")
        if role == "orchestrator" and name in ("answer-user", "reject"):
            return args.get("text")
        if role == "orchestrator" and name == "ask-user":
            return args.get("question")
        if role == "orchestrator" and name == "delegate":
            return {"server-name": args.get("server-name"), "prompt": args.get("prompt")}
        if role == "inspector" and name == "ask-user":
            return args.get("question")
        if role == "curator" and name == "QA":
            return args.get("question")
        if role == "curator" and name == "deny":
            return args.get("reason")
        if role == "curator" and name == "confirmation":
            return {
                "server-name": args.get("server-name"),
                "short-desc": args.get("short-desc"),
                "tags-short-desc": args.get("tags-short-desc"),
            }
    return None


async def run_system_i06_scenario(
    *,
    test_id: str,
    test_hash: str | None,
    variant: str,
    repeat: int,
    role: RoleName,
    state: WorkGraphState | LocalAgentRunState | AddGraphState,
    instruction: str,
    scripted_client: ScriptedAttemptClient,
    context_gate: ContextGateProtocol,
    budget: SessionCallBudget,
    steps: int,
    journal_store: JournalStore | None = None,
    handle_executor: Callable[[Any], Any] | None = None,
    loaded_package: LoadedPackage | None = None,
    session_state: WorkGraphState | None = None,
    parent_context: TelemetryParentContext | None = None,
    eval_unit_ref: str | None = None,
    utc_now: Callable[[], datetime] | None = None,
    id_generator: Callable[[str], str] | None = None,
    clock_source: str = "scenario_clock",
    turn_sink: RoleTurnEventSink | None = None,
    bundle_export_dir: Path | None = None,
    bundle_manifest_extra: Mapping[str, Any] | None = None,
    request_id_override: str | None = None,
) -> tuple[SystemOutcomeRecord, list[NormalizedEvent], FormatScoreReport]:
    """Execute a ``system`` scenario directly over Group I's ``ScriptedAttemptClient`` (I06 / ``F03-T03``, ``O-02-T13``).

    - Runs pre-start ``check_eval_variant_ready`` when ``loaded_package`` is provided (0 calls,
      ``incomplete`` if mandatory input fixture is missing).
    - Opens one technical request root (``request_kind="eval_system"``, ``sli_excluded=True``)
      and invokes Group A's shared ``begin_role_turn`` for every executed role turn, with zero
      fabricated ``delegate`` events and zero real HTTP POSTs.
    - Uses ``scripted_client.bind_context(...)`` so ``TurnRunner`` enforces ``is_fixture=True``,
      lossless ``ScriptedProvenance`` ``fixture_ref``, and scrubs real-generation fields.
    - FAILS ``SystemOutcomeRecord`` on BOTH ``ScriptedQueueExhaustedError`` (extra attempt past
      exhaustion) AND ``ScriptedQueueLeftoverError`` (unconsumed leftover items via
      ``scripted_client.assert_complete()``).
    """
    if loaded_package is not None:
        readiness = check_eval_variant_ready(loaded_package, variant, leaf_version=EVAL_FORMAT_VERSION)
        if not readiness.is_ready:
            return (
                SystemOutcomeRecord(
                    test_id=test_id,
                    test_hash=test_hash,
                    variant=variant,
                    repeat=repeat,
                    status="incomplete",
                    reason=readiness.reason or "missing_scripted_fixture",
                    details={"missing_fixtures": list(readiness.missing_fixtures)},
                ),
                [],
                FormatScoreReport(),
            )

    clock_fn = utc_now if utc_now is not None else (lambda: datetime.now(UTC))

    if journal_store is None:
        engine = create_sqlite_engine("sqlite:///:memory:")
        create_schema(engine)
        journal_store = JournalStore(engine, env="eval")

    session_id = getattr(
        state,
        "thread_id",
        id_generator("sys") if id_generator is not None else f"sys-{uuid4().hex[:8]}",
    )
    mode = "add" if role in ("inspector", "curator") else "work"
    existing_events = journal_store.list_events(scope_kind="session", scope_id=session_id)
    if not existing_events:
        journal_store.open_session(
            session_id,
            mode=mode,
            ts=clock_fn(),
            clock_source=clock_source,
            sli_excluded=True,
            env="eval",
        )
        existing_events = journal_store.list_events(scope_kind="session", scope_id=session_id)
    baseline_seq = existing_events[-1].seq if existing_events else 0

    observer = JournalStoreTurnObserver(journal_store)
    runner = TurnRunner(
        scripted_client,
        context_gate,
        admission=budget,
        observer=observer,
        utc_now=clock_fn,
    )
    sink = EvalJournalDispatchSink(journal_store)
    effective_turn_sink = compose_turn_event_sinks(
        make_journal_turn_event_sink(journal_store),
        turn_sink,
    )
    handle_catalog_fn = lambda r, tags: available("local" if r == "local_agent" else r, list(tags))

    queue_error: str | None = None
    last_close_reason: str | None = None
    effective_session_state = session_state
    if effective_session_state is None and isinstance(state, LocalAgentRunState):
        effective_session_state = WorkGraphState(
            thread_id=session_id,
            initial_prompt=state.prompt,
            initial_prompt_received_at=clock_fn().isoformat(),
            servers=(),
        )
    fixture_ref_str = scripted_client.provenance.to_fixture_ref()
    resolved_eval_unit_ref = eval_unit_ref or _safe_eval_unit_ref("system", test_id, variant)
    observed_request_id: str | None = parent_context.request_id if parent_context is not None else None
    observed_trace_id: str | None = parent_context.trace_id if parent_context is not None else None

    from stackhand.agents.work_graph import work_state_to_dict

    initial_state_snapshot: dict[str, Any] | None = (
        work_state_to_dict(state) if isinstance(state, WorkGraphState) else None
    )

    req_cm: Any
    if parent_context is None:
        req_cm = journal_store.open_technical_request(
            scope_kind="session",
            scope_id=session_id,
            request_kind="eval_system",
            eval_unit_ref=resolved_eval_unit_ref,
            repeat_no=repeat,
            request_id=request_id_override or (id_generator("req") if id_generator is not None else None),
            ts=clock_fn(),
            clock_source=clock_source,
            env="eval",
        )
    else:
        req_cm = contextlib.nullcontext(None)

    with req_cm as tech_req:
        if tech_req is not None:
            active_parent_context: TelemetryParentContext | None = tech_req.telemetry_parent
            observed_request_id = tech_req.request_id
            observed_trace_id = tech_req.trace_id
        else:
            active_parent_context = parent_context

        for step_idx in range(1, steps + 1):
            if isinstance(state, (WorkGraphState, AddGraphState)) and state.closed_reason is not None:
                last_close_reason = state.closed_reason
                break
            if (
                isinstance(state, LocalAgentRunState)
                and effective_session_state is not None
                and effective_session_state.closed_reason is not None
            ):
                last_close_reason = effective_session_state.closed_reason
                break

            turn_id = f"sys-turn-{step_idx}"
            mc_id = id_generator(f"sys-mc-{step_idx}") if id_generator is not None else f"sys-mc-{step_idx}"

            turn_handle = begin_role_turn(
                state=state,
                session_id=session_id,
                turn_id=turn_id,
                model_call_id=mc_id,
                session_state=effective_session_state,
                journal=journal_store,
                turn_sink=turn_sink,
                parent_context=active_parent_context,
                utc_now=clock_fn,
            )
            with turn_handle:
                if role == "local_agent":
                    assert isinstance(state, LocalAgentRunState)
                    minput = assemble_local_agent_input(
                        state,
                        instruction=instruction,
                        handle_catalog=handle_catalog_fn,
                    )
                elif role == "orchestrator":
                    assert isinstance(state, WorkGraphState)
                    minput = assemble_orchestrator_input(state, instruction=instruction)
                elif role == "inspector":
                    assert isinstance(state, AddGraphState)
                    minput = assemble_inspector_input(
                        state,
                        instruction=instruction,
                        handle_catalog=handle_catalog_fn,
                    )
                else:
                    assert isinstance(state, AddGraphState)
                    minput = assemble_curator_input(state, instruction=instruction)

                turn_handle.record_state_reads_for_state(state)
                before_quotas = _snapshot_direct_quotas(state, role)

                tctx = scripted_client.bind_context(
                    session_id=session_id,
                    role=role,
                    turn_id=turn_id,
                    model_call_id=mc_id,
                    run_id=state.run_id if isinstance(state, LocalAgentRunState) else None,
                    server_id=state.server_id if isinstance(state, LocalAgentRunState) else None,
                    expected_tool=True,
                    env="eval",
                    trace_id=None,
                    span_id=None,
                )
                try:
                    outcome = await runner.run_turn(minput, context=tctx)
                except ScriptedQueueExhaustedError as exc:
                    queue_error = f"scripted_queue_exhausted: {exc}"
                    turn_handle.finish(
                        outcome="error",
                        model_call_id=mc_id,
                        error_code="scripted_queue_exhausted",
                    )
                    break

                meta = TurnMetadata(
                    session_id=session_id,
                    turn_id=tctx.turn_id,
                    model_call_id=mc_id,
                    run_id=state.run_id if isinstance(state, LocalAgentRunState) else None,
                    server_id=state.server_id if isinstance(state, LocalAgentRunState) else None,
                    ts=clock_fn(),
                    is_fixture=True,
                    fixture_ref=fixture_ref_str,
                    trace_id=None,
                    span_id=None,
                    parent_context=turn_handle.child_parent_context,
                )
                decision = await adispatch_turn(
                    outcome,
                    state=state,
                    session_state=effective_session_state,
                    tools=minput.tools,
                    executor=handle_executor,
                    servers=state.servers if isinstance(state, WorkGraphState) else None,
                    artifact=state.artifact if isinstance(state, AddGraphState) else None,
                    event_sink=sink,
                    meta=meta,
                    turn_sink=effective_turn_sink,
                )
                after_quotas = _snapshot_direct_quotas(state, role)
                if after_quotas != before_quotas:
                    turn_handle.record_state_write(
                        field_name="quotas",
                        phase="applied",
                        call_id=decision.call_id,
                        before_safe=before_quotas,
                        after_safe=after_quotas,
                    )
                if decision.kind == "close":
                    last_close_reason = decision.close_reason
                    if isinstance(decision.close_reason, str) and decision.close_reason:
                        turn_handle.record_state_write(
                            field_name="closed_reason",
                            phase="applied",
                            call_id=decision.call_id,
                            after_safe={"closed_reason": decision.close_reason},
                            close_reason=decision.close_reason,
                        )
                        journal_store.close_session(
                            session_id,
                            reason=decision.close_reason,
                            ts=clock_fn(),
                            clock_source=clock_source,
                            sli_excluded=True,
                        )
                    turn_handle.finish(
                        outcome="closed",
                        model_call_id=mc_id,
                        call_id=decision.call_id,
                        action_name=decision.action_name,
                        close_reason=decision.close_reason,
                    )
                    break
                first_problem_dict = (
                    decision.problem.to_journal_first_problem()
                    if decision.problem is not None
                    else None
                )
                first_problem_path = (
                    str(first_problem_dict["path"])
                    if isinstance(first_problem_dict, Mapping) and isinstance(first_problem_dict.get("path"), str)
                    else None
                )
                turn_handle.finish(
                    outcome="ok" if decision.executed else ("rejected" if not decision.format_valid else decision.kind),
                    model_call_id=mc_id,
                    call_id=decision.call_id,
                    action_name=decision.action_name,
                    first_problem=first_problem_dict,
                    first_problem_path=first_problem_path,
                )

        if tech_req is not None:
            sys_req_outcome = (
                "failed"
                if queue_error is not None
                else ("closed" if last_close_reason is not None else "completed")
            )
            journal_store.finish_request(
                tech_req.request_id,
                outcome=sys_req_outcome,
                close_reason=last_close_reason,
                ts=clock_fn(),
                clock_source=clock_source,
            )

    events = normalize_journal_events(journal_store, scope_kind="session", scope_id=session_id)
    fmt_report = score_format_events(events, mode="system")

    complete_error: str | None = queue_error
    if complete_error is None:
        try:
            scripted_client.assert_complete()
        except ScriptedQueueExhaustedError as exc:
            complete_error = f"scripted_queue_exhausted: {exc}"
        except ScriptedQueueLeftoverError as exc:
            complete_error = f"scripted_queue_unconsumed: {exc}"

    bundle_path_str: str | None = None
    bundle_inv_sha256: str | None = None
    if bundle_export_dir is not None:
        from stackhand.eval.replay import export_strict_v2_replay_bundle_from_journal

        extra_manifest = dict(bundle_manifest_extra or {})
        client_cfg = getattr(scripted_client, "config", None)
        if isinstance(client_cfg, ModelConfig):
            if extra_manifest.get("seed") is None:
                extra_manifest["seed"] = client_cfg.seed
            if not (
                isinstance(extra_manifest.get("model_tag"), str) and extra_manifest["model_tag"].strip()
            ):
                extra_manifest["model_tag"] = client_cfg.model
            if not _manifest_has_sampling_params(extra_manifest):
                extra_manifest["sampling_params"] = _model_config_to_sampling_params(client_cfg)
        export_res = export_strict_v2_replay_bundle_from_journal(
            journal_store,
            output_dir=bundle_export_dir,
            scope_keys=[("session", session_id)],
            bundle_id=f"sys-{test_id.replace('/', '_')}-{variant}-r{repeat}",
            manifest_extra=extra_manifest,
            direct_entry_snapshot={
                "entry_kind": "eval_system",
                "test_id": test_id,
                "variant": variant,
                "repeat": repeat,
                "role": role,
                "session_id": session_id,
                "baseline_seq": baseline_seq,
                "request_id": observed_request_id,
                "trace_id": observed_trace_id,
                "eval_unit_ref": resolved_eval_unit_ref,
                "instruction": instruction,
                "fixture_ref": fixture_ref_str,
                "steps": steps,
                "state": initial_state_snapshot,
            },
        )
        bundle_path_str = str(bundle_export_dir)
        bundle_inv_sha256 = export_res.write_result.inventory_sha256

    common_details: dict[str, Any] = {
        "consumed": scripted_client.consumed_count,
        "total_steps": scripted_client.total_steps,
        "remaining": scripted_client.remaining,
        "http_requests_count": scripted_client.http_requests_count,
        "close_reason": last_close_reason,
        "request_id": observed_request_id,
        "trace_id": observed_trace_id,
        "baseline_seq": baseline_seq,
        "fixture_ref": fixture_ref_str,
    }
    if bundle_path_str is not None:
        common_details["replay_bundle_path"] = bundle_path_str
        common_details["replay_bundle_inventory_sha256"] = bundle_inv_sha256

    if complete_error is not None:
        sys_outcome = SystemOutcomeRecord(
            test_id=test_id,
            test_hash=test_hash,
            variant=variant,
            repeat=repeat,
            status="fail",
            reason=complete_error,
            details={
                **common_details,
                "exhausted_calls": scripted_client.exhausted_calls,
            },
        )
    else:
        sys_outcome = SystemOutcomeRecord(
            test_id=test_id,
            test_hash=test_hash,
            variant=variant,
            repeat=repeat,
            status="pass",
            reason="Scripted I06 queue consumed cleanly with zero violations",
            details=common_details,
        )
    return sys_outcome, events, fmt_report


# ---------------------------------------------------------------------------
# Live E2E & Chain Scripted User Driver (F03-T04)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LiveSessionSnapshot:
    """Minimal snapshot interface matching ``SessionSnapshotResponse`` for scripted user matching."""

    session_id: str
    pending_id: str | None
    pending_kind: str | None  # "prompt" | "question" | "card" | None
    pending_allows: tuple[str, ...]
    closed_reason: str | None
    events: tuple[dict[str, Any], ...] = ()  # PublicStreamEvent/envelope dicts in seq order


@dataclass(frozen=True)
class SentUserCommand:
    """Audit record of one scripted user input actually dispatched to a live session."""

    turn_index: int
    step_index: int
    session_id: str
    command_id: str
    kind: str
    wait_id: str
    text: str | None = None
    matched_revision: int | None = None


@dataclass(frozen=True)
class ChainBreakPoint:
    """Exact point where scripted user halted WITHOUT sending the next input (``F03-T04``)."""

    turn_index: int
    test_id: str
    variant: str
    step_index: int
    expected_wait: dict[str, Any]
    observed_pending_id: str | None
    observed_pending_kind: str | None
    observed_card_revision: int | None
    observed_closed_reason: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScriptedRunResult:
    """Result of driving one ``e2e`` or multi-turn ``chain`` script against a live session."""

    ok: bool
    sent_commands: list[SentUserCommand] = field(default_factory=list)
    break_point: ChainBreakPoint | None = None
    passed_turns: int = 0
    total_turns: int = 0
    last_proven_turn: int | None = None


@runtime_checkable
class InteractiveSessionDriver(Protocol):
    """Transport protocol for driving live ``SessionManager`` or deterministic control sessions."""

    async def get_snapshot(self, session_id: str) -> LiveSessionSnapshot: ...

    async def send_input(
        self,
        session_id: str,
        *,
        command_id: str,
        kind: str,
        wait_id: str,
        text: str | None = None,
    ) -> None: ...

    async def open_new_session(self, mode: str) -> str: ...


class SessionManagerDriver:
    """Production ``InteractiveSessionDriver`` wired directly to ``stackhand.app.sessions.SessionManager``."""

    def __init__(self, manager: SessionManager) -> None:
        self._manager = manager

    async def get_snapshot(self, session_id: str) -> LiveSessionSnapshot:
        snap = await self._manager.get_snapshot(session_id)
        pending = snap.pending
        ev_dicts = tuple(
            {"seq": ev.seq, "data": ev.data.model_dump(mode="json")}
            for ev in snap.events
        )
        return LiveSessionSnapshot(
            session_id=snap.session_id,
            pending_id=pending.id if pending is not None else None,
            pending_kind=pending.kind if pending is not None else None,
            pending_allows=tuple(pending.allows) if pending is not None else (),
            closed_reason=snap.closed_reason,
            events=ev_dicts,
        )

    async def send_input(
        self,
        session_id: str,
        *,
        command_id: str,
        kind: str,
        wait_id: str,
        text: str | None = None,
    ) -> None:
        payload: dict[str, Any] = {"kind": kind, "wait_id": wait_id}
        if text is not None:
            payload["text"] = text
        await self._manager.submit_input(session_id, command_id=command_id, input_payload=payload)

    async def open_new_session(self, mode: str) -> str:
        from stackhand.app.schemas import CreateSessionRequest

        receipt = await self._manager.create_session(
            CreateSessionRequest(command_id=f"cmd-open-{uuid4().hex[:8]}", mode=mode)  # type: ignore[arg-type]
        )
        return receipt.session_id


def _find_card_revision_for_wait(snapshot: LiveSessionSnapshot, wait_id: str | None) -> int | None:
    if wait_id is None:
        return None
    for ev in reversed(snapshot.events):
        data = ev.get("data") if isinstance(ev.get("data"), Mapping) else ev
        if isinstance(data, Mapping) and data.get("type") == "card" and data.get("wait_id") == wait_id:
            rev = data.get("revision")
            if isinstance(rev, int):
                return rev
    return None


def _find_question_wait_id(snapshot: LiveSessionSnapshot, wait_id: str | None) -> str | None:
    if wait_id is None:
        return None
    for ev in reversed(snapshot.events):
        data = ev.get("data") if isinstance(ev.get("data"), Mapping) else ev
        if isinstance(data, Mapping) and data.get("type") == "question" and data.get("wait_id") == wait_id:
            return str(data["wait_id"])
    return None


class ScriptedUserDriver:
    """Strict scripted engineer matching live ``pending`` wait state & card revisions before every send.

    Enforces ``F03-T04`` / ``eval-case.md:45`` / ``runner.md:42``:
    - ``reply`` addresses the active question ``wait_id``.
    - After ``message``, a subsequent ``prompt`` reads fresh ``pending.id`` as ``input.wait_id``
      (never reusing a stale/consumed ``wait_id``).
    - Card ``remark`` / ``confirm`` / ``decline`` strictly verifies current card ``revision``.
    - On stale card revision, mismatched wait event, or closed session: DOES NOT send the next
      input and returns exact ``ChainBreakPoint``.
    """

    def __init__(self, driver: InteractiveSessionDriver) -> None:
        self._driver = driver

    async def execute_turns(
        self,
        *,
        initial_session_id: str,
        turns: Sequence[Mapping[str, Any]],
    ) -> ScriptedRunResult:
        session_id = initial_session_id
        consumed_wait_ids: set[str] = set()
        sent: list[SentUserCommand] = []
        passed_turns = 0
        last_proven: int | None = None

        for t_idx, turn in enumerate(turns):
            tid = str(turn.get("test_id") or f"turn-{t_idx + 1}")
            var = str(turn.get("variant") or "default")
            if turn.get("new_session") is True and t_idx > 0:
                session_id = await self._driver.open_new_session(str(turn.get("session_mode") or "work"))

            script_steps = list(turn.get("script") or ())
            for s_idx, step in enumerate(script_steps):
                wait_sel = dict(step.get("wait") or {})
                reply_spec = dict(step.get("reply") or {})
                reply_kind = str(reply_spec.get("kind") or "")
                reply_text = reply_spec.get("text")

                snap = await self._driver.get_snapshot(session_id)
                obs_rev = _find_card_revision_for_wait(snap, snap.pending_id)

                # 1. Closed session check -> NEVER send!
                if snap.closed_reason is not None:
                    return ScriptedRunResult(
                        ok=False,
                        sent_commands=sent,
                        break_point=ChainBreakPoint(
                            turn_index=t_idx,
                            test_id=tid,
                            variant=var,
                            step_index=s_idx,
                            expected_wait=wait_sel,
                            observed_pending_id=snap.pending_id,
                            observed_pending_kind=snap.pending_kind,
                            observed_card_revision=obs_rev,
                            observed_closed_reason=snap.closed_reason,
                            reason=f"session_closed:{snap.closed_reason}",
                        ),
                        passed_turns=passed_turns,
                        total_turns=len(turns),
                        last_proven_turn=last_proven,
                    )

                # 2. Pending wait must exist and be fresh (not already consumed!)
                if not snap.pending_id or not snap.pending_kind:
                    return ScriptedRunResult(
                        ok=False,
                        sent_commands=sent,
                        break_point=ChainBreakPoint(
                            turn_index=t_idx,
                            test_id=tid,
                            variant=var,
                            step_index=s_idx,
                            expected_wait=wait_sel,
                            observed_pending_id=snap.pending_id,
                            observed_pending_kind=snap.pending_kind,
                            observed_card_revision=obs_rev,
                            observed_closed_reason=snap.closed_reason,
                            reason="no_pending_wait",
                        ),
                        passed_turns=passed_turns,
                        total_turns=len(turns),
                        last_proven_turn=last_proven,
                    )

                if snap.pending_id in consumed_wait_ids:
                    return ScriptedRunResult(
                        ok=False,
                        sent_commands=sent,
                        break_point=ChainBreakPoint(
                            turn_index=t_idx,
                            test_id=tid,
                            variant=var,
                            step_index=s_idx,
                            expected_wait=wait_sel,
                            observed_pending_id=snap.pending_id,
                            observed_pending_kind=snap.pending_kind,
                            observed_card_revision=obs_rev,
                            observed_closed_reason=snap.closed_reason,
                            reason=f"stale_wait_id:{snap.pending_id}",
                        ),
                        passed_turns=passed_turns,
                        total_turns=len(turns),
                        last_proven_turn=last_proven,
                    )

                # 3. Validate wait selector: allows / event / revision
                expected_allows = wait_sel.get("allows")
                expected_event = wait_sel.get("event")
                expected_revision = wait_sel.get("revision")

                if expected_allows is not None and expected_allows not in snap.pending_allows:
                    return ScriptedRunResult(
                        ok=False,
                        sent_commands=sent,
                        break_point=ChainBreakPoint(
                            turn_index=t_idx,
                            test_id=tid,
                            variant=var,
                            step_index=s_idx,
                            expected_wait=wait_sel,
                            observed_pending_id=snap.pending_id,
                            observed_pending_kind=snap.pending_kind,
                            observed_card_revision=obs_rev,
                            observed_closed_reason=snap.closed_reason,
                            reason=(
                                f"wait_allows_mismatch: expected {expected_allows!r}, "
                                f"observed allows={list(snap.pending_allows)}"
                            ),
                        ),
                        passed_turns=passed_turns,
                        total_turns=len(turns),
                        last_proven_turn=last_proven,
                    )

                if expected_event == "question":
                    q_wid = _find_question_wait_id(snap, snap.pending_id)
                    if snap.pending_kind != "question" or q_wid != snap.pending_id:
                        return ScriptedRunResult(
                            ok=False,
                            sent_commands=sent,
                            break_point=ChainBreakPoint(
                                turn_index=t_idx,
                                test_id=tid,
                                variant=var,
                                step_index=s_idx,
                                expected_wait=wait_sel,
                                observed_pending_id=snap.pending_id,
                                observed_pending_kind=snap.pending_kind,
                                observed_card_revision=obs_rev,
                                observed_closed_reason=snap.closed_reason,
                                reason=f"expected_question_wait: observed pending_kind={snap.pending_kind!r}",
                            ),
                            passed_turns=passed_turns,
                            total_turns=len(turns),
                            last_proven_turn=last_proven,
                        )

                if expected_event == "card":
                    if snap.pending_kind != "card":
                        return ScriptedRunResult(
                            ok=False,
                            sent_commands=sent,
                            break_point=ChainBreakPoint(
                                turn_index=t_idx,
                                test_id=tid,
                                variant=var,
                                step_index=s_idx,
                                expected_wait=wait_sel,
                                observed_pending_id=snap.pending_id,
                                observed_pending_kind=snap.pending_kind,
                                observed_card_revision=obs_rev,
                                observed_closed_reason=snap.closed_reason,
                                reason=f"expected_card_wait: observed pending_kind={snap.pending_kind!r}",
                            ),
                            passed_turns=passed_turns,
                            total_turns=len(turns),
                            last_proven_turn=last_proven,
                        )
                    if expected_revision is not None and obs_rev != expected_revision:
                        return ScriptedRunResult(
                            ok=False,
                            sent_commands=sent,
                            break_point=ChainBreakPoint(
                                turn_index=t_idx,
                                test_id=tid,
                                variant=var,
                                step_index=s_idx,
                                expected_wait=wait_sel,
                                observed_pending_id=snap.pending_id,
                                observed_pending_kind=snap.pending_kind,
                                observed_card_revision=obs_rev,
                                observed_closed_reason=snap.closed_reason,
                                reason=(
                                    f"stale_or_mismatched_card_revision: expected revision "
                                    f"{expected_revision}, observed {obs_rev}"
                                ),
                            ),
                            passed_turns=passed_turns,
                            total_turns=len(turns),
                            last_proven_turn=last_proven,
                        )

                if reply_kind and reply_kind not in snap.pending_allows:
                    return ScriptedRunResult(
                        ok=False,
                        sent_commands=sent,
                        break_point=ChainBreakPoint(
                            turn_index=t_idx,
                            test_id=tid,
                            variant=var,
                            step_index=s_idx,
                            expected_wait=wait_sel,
                            observed_pending_id=snap.pending_id,
                            observed_pending_kind=snap.pending_kind,
                            observed_card_revision=obs_rev,
                            observed_closed_reason=snap.closed_reason,
                            reason=f"reply_kind_not_allowed:{reply_kind}",
                        ),
                        passed_turns=passed_turns,
                        total_turns=len(turns),
                        last_proven_turn=last_proven,
                    )

                cmd_id = f"cmd-t{t_idx + 1}-s{s_idx + 1}-{uuid4().hex[:8]}"
                await self._driver.send_input(
                    session_id,
                    command_id=cmd_id,
                    kind=reply_kind,
                    wait_id=snap.pending_id,
                    text=str(reply_text) if reply_text is not None else None,
                )
                consumed_wait_ids.add(snap.pending_id)
                sent.append(
                    SentUserCommand(
                        turn_index=t_idx,
                        step_index=s_idx,
                        session_id=session_id,
                        command_id=cmd_id,
                        kind=reply_kind,
                        wait_id=snap.pending_id,
                        text=str(reply_text) if reply_text is not None else None,
                        matched_revision=obs_rev,
                    )
                )

            passed_turns += 1
            last_proven = t_idx

        return ScriptedRunResult(
            ok=True,
            sent_commands=sent,
            break_point=None,
            passed_turns=passed_turns,
            total_turns=len(turns),
            last_proven_turn=last_proven,
        )


# ---------------------------------------------------------------------------
# Reproducible runs/<id>/ Manifest, Observations & Summary Writer (Inv 5)
# ---------------------------------------------------------------------------


def build_run_manifest(
    *,
    run_id: str,
    config: EvalRunConfig,
    plan: SelectionPlan,
    role_prompt_hashes: Mapping[str, str],
    judge_config: JudgeManifestConfig,
    build_profile: BuildProfile | None = None,
    build_identity: RunBuildIdentity | None = None,
    sandbox_images: Mapping[str, Mapping[str, str]] | None = None,
    prompt_candidate: str | None = None,
    handle_variant: str | None = None,
) -> dict[str, Any]:
    """Assemble reproducible ``runs/<id>/manifest.json`` covering Inv 5 & RD-001."""
    seeds: dict[str, dict[str, int]] = {}
    selected_leaves: list[dict[str, Any]] = []
    for target in plan.targets:
        rep_map = {
            str(rep): compute_seed(target.test_id, rep)
            for rep in range(1, config.repeats + 1)
        }
        leaf_entry: dict[str, Any] = {
            "test_id": target.test_id,
            "kind": target.kind,
            "role": target.role,
            "codes": list(target.codes),
            "step": target.step,
            "test_hash": target.effective_test_hash,
            "hash_verified": target.hash_verified,
            "applicable_variants": list(target.applicable_variants),
        }
        seed_key = target.test_id
        try:
            assert_no_secrets({target.test_id: None}, path="$.seeds_key_check")
        except Exception:  # noqa: BLE001
            seed_key = (
                f"hash:{target.effective_test_hash or hashlib.sha256(target.test_id.encode('utf-8')).hexdigest()}"
            )
            leaf_entry["seeds"] = dict(rep_map)
        seeds[seed_key] = rep_map
        selected_leaves.append(leaf_entry)

    model_block = normalize_model_manifest_block(
        build_identity=build_identity,
        build_profile=build_profile,
        model_override=(
            {
                "model_tag": config.model_tag,
                "sampling_params": {
                    **(
                        {"temperature": config.temperature}
                        if config.temperature is not None
                        else {}
                    ),
                    **({"think": config.think} if config.think is not None else {}),
                },
            }
            if (config.model_tag is not None or config.temperature is not None or config.think is not None)
            else None
        ),
    )

    norm_prompts: dict[str, str] = {}
    for k, v in role_prompt_hashes.items():
        key = "local_agent" if k == "local" else str(k)
        norm_prompts[key] = str(v)
    sorted_prompts = dict(sorted(norm_prompts.items()))
    resolved_prompt_cand = (
        resolve_prompt_candidate(prompt_candidate)
        if prompt_candidate is not None
        else resolve_prompt_candidate(config.prompt_candidate)
    )
    resolved_handle_var = (
        resolve_handle_variant(handle_variant)
        if handle_variant is not None
        else resolve_handle_variant(config.handle_variant)
    )

    manifest: dict[str, Any] = {
        "run_id": run_id,
        "created_at": datetime.now(UTC).isoformat(),
        "label": config.label,
        "methodology_version": METHODOLOGY_VERSION,
        "dataset_version": EVAL_FORMAT_VERSION,
        "dataset_hash": compute_dataset_hash(config.tests_dir),
        "selection": {
            "mode": config.mode,
            "modes": [config.mode],
            "portion": config.portion,
            "test_ids": list(config.test_ids),
            "codes": list(config.codes),
            "variants": list(config.variants),
            "repeats": config.repeats,
            "selected_leaves": selected_leaves,
            "exclusions": list(plan.exclusions),
        },
        "seed_scheme": SEED_SCHEME,
        "seeds": seeds,
        "prompt_candidate": resolved_prompt_cand,
        "role_prompt_hashes": sorted_prompts,
        "prompt_hashes": dict(sorted_prompts),
        "model": model_block or None,
        "judge": judge_config.to_dict(),
        "pricing": {
            "gpu_hourly_rate_usd": 0.50,
            "currency": "USD",
            "rate_source": "RD-003",
        },
    }
    if resolved_handle_var is not None:
        manifest["handle_variant"] = resolved_handle_var
    if sandbox_images is not None:
        manifest["sandbox_images"] = {
            str(host): {str(k): str(v) for k, v in meta.items()}
            for host, meta in sorted(sandbox_images.items())
        }
    assert_no_secrets(manifest)
    return manifest


def write_run_artifacts(
    *,
    runs_dir: Path | str,
    run_id: str,
    manifest: Mapping[str, Any],
    observation_records: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
) -> Path:
    """Persist ``manifest.json``, ``observations.jsonl``, and ``summary.json`` under ``runs/<id>/``."""
    assert_no_secrets(manifest, path="$.manifest")
    assert_no_secrets(summary, path="$.summary")
    for idx, rec in enumerate(observation_records):
        assert_no_secrets(rec, path=f"$.observations[{idx}]")

    out_dir = Path(runs_dir) / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    obs_dir = out_dir / "observations"
    obs_dir.mkdir(parents=True, exist_ok=True)

    (out_dir / "manifest.json").write_text(
        json.dumps(dict(manifest), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    lines = [json.dumps(dict(rec), ensure_ascii=False, separators=(",", ":")) for rec in observation_records]
    (out_dir / "observations.jsonl").write_text(
        ("\n".join(lines) + "\n") if lines else "",
        encoding="utf-8",
    )

    for idx, rec in enumerate(observation_records):
        tid_safe = str(rec.get("test_id") or f"obs-{idx}").replace("/", "__")
        var_safe = str(rec.get("variant") or "default")
        rep_safe = str(rec.get("repeat") or 1)
        obs_file = obs_dir / f"{idx + 1:04d}-{tid_safe}-{var_safe}-r{rep_safe}.json"
        obs_file.write_text(
            json.dumps(dict(rec), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    (out_dir / "summary.json").write_text(
        json.dumps(dict(summary), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return out_dir


def recompute_run_summary(run_dir: Path | str, *, write: bool = True) -> dict[str, Any]:
    """Recompute ``summary.json`` strictly from ``manifest.json`` + ``observations.jsonl`` (Inv 5 / E-F05)."""
    return recompute_reproducible_summary(run_dir, write=write)


# ---------------------------------------------------------------------------
# Top-Level Unified Run Coordinator
# ---------------------------------------------------------------------------


def execute_eval_run(
    config: EvalRunConfig,
    *,
    attempt_client_factory: Callable[[str, int, BuildProfile], AttemptClient] | None = None,
    context_gate: ContextGateProtocol | None = None,
    judge_client: JudgeClientProtocol | None = None,
    sandbox_manager: SandboxManager | None = None,
    sandbox_images: Mapping[str, Mapping[str, str]] | None = None,
    stand_unit_executor: Callable[
        [SelectedTarget, LoadedVariant, int, PreparedSandboxUnit],
        Any,
    ]
    | None = None,
) -> dict[str, Any]:
    """Execute a complete evaluation run according to ``EvalRunConfig`` and persist ``runs/<id>/``."""
    return asyncio.run(
        aexecute_eval_run(
            config,
            attempt_client_factory=attempt_client_factory,
            context_gate=context_gate,
            judge_client=judge_client,
            sandbox_manager=sandbox_manager,
            sandbox_images=sandbox_images,
            stand_unit_executor=stand_unit_executor,
        )
    )


async def aexecute_eval_run(
    config: EvalRunConfig,
    *,
    attempt_client_factory: Callable[[str, int, BuildProfile], AttemptClient] | None = None,
    context_gate: ContextGateProtocol | None = None,
    judge_client: JudgeClientProtocol | None = None,
    sandbox_manager: SandboxManager | None = None,
    sandbox_images: Mapping[str, Mapping[str, str]] | None = None,
    stand_unit_executor: Callable[
        [SelectedTarget, LoadedVariant, int, PreparedSandboxUnit],
        Any,
    ]
    | None = None,
) -> dict[str, Any]:
    """Async entrypoint for unified eval execution."""
    run_id = config.resolved_run_id()
    plan = select_eval_targets(config)
    resolved_prompt_cand = resolve_prompt_candidate(config.prompt_candidate)
    resolved_handle_var = resolve_handle_variant(config.handle_variant)
    role_prompts, role_prompt_hashes = load_role_prompts(
        config.prompts_dir,
        prompt_candidate=resolved_prompt_cand,
    )

    try:
        profile = get_build_profile(config.model_profile)
    except KeyError:
        profile = get_build_profile("qwen38-27b")

    resolved_judge_client: JudgeClientProtocol | None = judge_client
    if resolved_judge_client is None and config.judge_enabled:
        resolved_judge_client = CodexJudgeClient(codex_bin=config.codex_bin)

    judge_manifest = (
        resolved_judge_client.manifest_config()
        if resolved_judge_client is not None
        else JudgeManifestConfig()
    )

    manifest = build_run_manifest(
        run_id=run_id,
        config=config,
        plan=plan,
        role_prompt_hashes=role_prompt_hashes,
        judge_config=judge_manifest,
        build_profile=profile,
        sandbox_images=sandbox_images,
        prompt_candidate=resolved_prompt_cand,
        handle_variant=resolved_handle_var,
    )

    if config.dry_run:
        summary = build_run_summary(
            run_id=run_id,
            observations=[],
            expected_units_by_metric=plan.expected_units_by_metric,
            excluded_variants=plan.exclusions,
        )
        return {
            "run_id": run_id,
            "dry_run": True,
            "plan": plan.to_dict(),
            "manifest": manifest,
            "summary": summary,
        }

    if context_gate is not None:
        gate: ContextGateProtocol = context_gate
    elif attempt_client_factory is None:
        try:
            gate = ContextBudgetGate(profile)
        except (OSError, ValueError):
            gate = PermissiveContextGate(
                num_ctx=profile.num_ctx,
                num_predict=profile.num_predict,
                profile=profile,
            )
    else:
        gate = PermissiveContextGate(
            num_ctx=profile.num_ctx,
            num_predict=profile.num_predict,
            profile=profile,
        )

    def _default_client_factory(tid: str, rep: int, prof: BuildProfile) -> AttemptClient:
        seed = compute_seed(tid, rep)
        cfg = ModelConfig(
            model=config.model_tag or prof.model_tag,
            seed=seed,
            think=config.think if config.think is not None else prof.think,
            num_ctx=prof.num_ctx,
            num_predict=prof.num_predict,
            temperature=config.temperature if config.temperature is not None else prof.temperature,
            top_p=prof.top_p,
            top_k=prof.top_k,
            truncate=prof.truncate,
        )
        return OllamaAttempt(cfg, base_url=config.ollama_url)

    client_factory = attempt_client_factory or _default_client_factory

    obs_records: list[dict[str, Any]] = []
    all_metric_obs: list[MetricObservation] = []
    all_new_events: list[NormalizedEvent] = []
    judge_calls = 0

    with scoped_eval_variant_env(
        prompt_candidate=resolved_prompt_cand,
        handle_variant=resolved_handle_var,
    ):
        for target in plan.targets:
            pkg = target.package
            for vkey in target.applicable_variants:
                lvar = pkg.variants[vkey]
                for rep in range(1, config.repeats + 1):
                    seed = compute_seed(target.test_id, rep)

                    # Missing input fixture -> skip execution with diagnostic reason (F03-T02)
                    if not lvar.executable:
                        skip_reason = (
                            lvar.diagnostics[0].code if lvar.diagnostics else "missing_input_fixture"
                        )
                        m_obs_list: list[MetricObservation] = []
                        for mname in lvar.metrics:
                            mo = MetricObservation(
                                test_id=target.test_id,
                                test_hash=target.effective_test_hash,
                                variant=vkey,
                                repeat=rep,
                                metric=mname,
                                status="incomplete",
                                reason=skip_reason,
                                kind=target.kind or "node-isolate",
                            )
                            m_obs_list.append(mo)
                            all_metric_obs.append(mo)
                        obs_records.append(
                            {
                                "test_id": target.test_id,
                                "test_hash": target.effective_test_hash,
                                "variant": vkey,
                                "repeat": rep,
                                "seed": seed,
                                "kind": target.kind,
                                "step": target.step,
                                "codes": list(target.codes),
                                "skipped": True,
                                "skip_reason": skip_reason,
                                "completeness": JournalCompleteness(
                                    complete=False,
                                    reason=skip_reason,
                                ).to_dict(),
                                "new_events": [],
                                "metric_observations": [asdict(m) for m in m_obs_list],
                                "diagnostics": [asdict(d) for d in lvar.diagnostics],
                            }
                        )
                        continue

                    if pkg.kind == "node-isolate":
                        client = client_factory(target.test_id, rep, profile)
                        res = await run_node_isolate_variant(
                            pkg=pkg,
                            variant=lvar,
                            repeat=rep,
                            attempt_client=client,
                            context_gate=gate,
                            role_prompts=role_prompts,
                            role_prompt_hashes=role_prompt_hashes,
                            judge_client=resolved_judge_client,
                            max_steps=config.max_node_steps,
                        )
                        all_metric_obs.extend(res.observations)
                        all_new_events.extend(res.new_events)
                        judge_calls += len(res.judge_results)
                        obs_records.append(
                            {
                                "test_id": res.test_id,
                                "test_hash": res.test_hash,
                                "variant": res.variant,
                                "repeat": res.repeat,
                                "seed": res.seed,
                                "kind": "node-isolate",
                                "role": res.role,
                                "step": target.step,
                                "codes": list(target.codes),
                                "session_id": res.session_id,
                                "baseline_seq": res.baseline_seq,
                                "completeness": res.completeness.to_dict(),
                                "prior_events": [e.to_dict() for e in res.prior_events],
                                "new_events": [e.to_dict() for e in res.new_events],
                                "call_ids": [e.call_id for e in res.new_events if e.call_id],
                                "model_call_ids": sorted(
                                    {e.model_call_id for e in res.new_events if e.model_call_id}
                                ),
                                "format_report": res.format_report.to_dict(),
                                "rb_results": {k: v.to_dict() for k, v in res.rb_results.items()},
                                "judge_results": {k: v.to_dict() for k, v in res.judge_results.items()},
                                "metric_observations": [asdict(m) for m in res.observations],
                                "is_fixture_sources": res.is_fixture_sources,
                                "diagnostics": res.diagnostics,
                            }
                        )
                    elif sandbox_manager is not None:
                        raw_input: dict[str, Any] = dict(lvar.input_data or {})
                        stand_raw = str(raw_input.get("stand") or "I")
                        stand_name: StandName = (
                            stand_raw if stand_raw in ("M", "I", "K", "K-20") else "I"  # type: ignore[assignment]
                        )
                        sqlite_recs = raw_input.get("sqlite_records")
                        unit_mode: Literal["e2e", "system", "chain"] = (
                            "chain"
                            if target.is_chain
                            else ("system" if target.kind == "system" else "e2e")
                        )
                        unit_key = IsolationUnitKey(
                            test_id=target.test_id,
                            variant=vkey,
                            repeat=rep,
                            mode=unit_mode,
                            chain_id=target.test_id if target.is_chain else None,
                        )
                        try:
                            prepared_unit = await sandbox_manager.prepare_unit(
                                unit_key,
                                stand=stand_name,
                                sqlite_records=sqlite_recs if isinstance(sqlite_recs, list) else None,
                                check_phase=False,
                            )
                        except StandPrepIncompleteError as exc:
                            obs_records.append(
                                {
                                    "test_id": target.test_id,
                                    "test_hash": target.effective_test_hash,
                                    "variant": vkey,
                                    "repeat": rep,
                                    "seed": seed,
                                    "kind": target.kind,
                                    "step": target.step,
                                    "codes": list(target.codes),
                                    "skipped": True,
                                    "skip_reason": "stand_prep_mismatch",
                                    "stand_prep_mismatch": True,
                                    "model_error": False,
                                    "mismatch_reasons": list(exc.report.mismatch_reasons),
                                    "completeness": JournalCompleteness(
                                        complete=False,
                                        reason="stand_prep_mismatch",
                                    ).to_dict(),
                                    "new_events": [],
                                    "metric_observations": [],
                                    "diagnostics": [],
                                }
                            )
                            continue

                        aborted = False
                        exec_payload: dict[str, Any] = {}
                        try:
                            if stand_unit_executor is not None:
                                exec_payload = await stand_unit_executor(target, lvar, rep, prepared_unit)
                        except BaseException:
                            aborted = True
                            raise
                        finally:
                            fin = await sandbox_manager.finalize_unit(
                                prepared_unit,
                                aborted=aborted,
                                test_hash=target.effective_test_hash,
                                scenario_code=target.codes[0] if target.codes else None,
                            )

                        if stand_unit_executor is not None:
                            obs_records.append(
                                {
                                    "test_id": target.test_id,
                                    "test_hash": target.effective_test_hash,
                                    "variant": vkey,
                                    "repeat": rep,
                                    "seed": seed,
                                    "kind": target.kind,
                                    "step": target.step,
                                    "codes": list(target.codes),
                                    "stand": stand_name,
                                    "pre_cleanup_export_dir": fin.pre_cleanup_export_dir,
                                    "gpu_override_removed": fin.gpu_override_removed,
                                    **exec_payload,
                                }
                            )
                        else:
                            obs_records.append(
                                {
                                    "test_id": target.test_id,
                                    "test_hash": target.effective_test_hash,
                                    "variant": vkey,
                                    "repeat": rep,
                                    "seed": seed,
                                    "kind": target.kind,
                                    "step": target.step,
                                    "codes": list(target.codes),
                                    "stand": stand_name,
                                    "sandbox_prepared": True,
                                    "skipped": True,
                                    "skip_reason": "stand_unit_executor_not_configured",
                                    "completeness": JournalCompleteness(
                                        complete=False,
                                        reason="stand_unit_executor_not_configured",
                                    ).to_dict(),
                                    "new_events": [],
                                    "metric_observations": [],
                                    "diagnostics": [],
                                }
                            )
                    else:
                        # Live stand e2e / system / chain placeholder record when invoked without live stand driver
                        obs_records.append(
                            {
                                "test_id": target.test_id,
                                "test_hash": target.effective_test_hash,
                                "variant": vkey,
                                "repeat": rep,
                                "seed": seed,
                                "kind": target.kind,
                                "step": target.step,
                                "codes": list(target.codes),
                                "skipped": True,
                                "skip_reason": "live_stand_driver_required",
                                "completeness": JournalCompleteness(
                                    complete=False,
                                    reason="live_stand_driver_required",
                                ).to_dict(),
                                "new_events": [],
                                "metric_observations": [],
                                "diagnostics": [],
                            }
                        )

    summary = recompute_reproducible_summary(
        manifest,
        obs_records,
        expected_units_by_metric=plan.expected_units_by_metric,
        write=False,
    )
    out_dir = write_run_artifacts(
        runs_dir=config.runs_dir,
        run_id=run_id,
        manifest=manifest,
        observation_records=obs_records,
        summary=summary,
    )
    return {
        "run_id": run_id,
        "run_dir": str(out_dir),
        "plan": plan.to_dict(),
        "manifest": manifest,
        "summary": summary,
    }


__all__ = [
    "BASELINE_PROMPT_CANDIDATE_ALIASES",
    "DEFAULT_ROLE_PROMPTS_DIR",
    "EVAL_FORMAT_VERSION",
    "HANDLE_VARIANT_ENV_VAR",
    "PROMPT_CANDIDATE_ENV_VAR",
    "ROLE_PROMPT_FILES",
    "SEED_SCHEME",
    "ChainBreakPoint",
    "EvalJournalDispatchSink",
    "EvalMode",
    "EvalPortion",
    "EvalRunConfig",
    "InteractiveSessionDriver",
    "LiveSessionSnapshot",
    "NodeIsolateRunResult",
    "PermissiveContextGate",
    "PromptCandidateNotFoundError",
    "ScriptedAttemptClient",
    "ScriptedProvenance",
    "ScriptedQueueExhaustedError",
    "ScriptedQueueLeftoverError",
    "ScriptedRunResult",
    "ScriptedScenarioError",
    "ScriptedUserDriver",
    "SelectedTarget",
    "SelectionPlan",
    "SentUserCommand",
    "SessionManagerDriver",
    "aexecute_eval_run",
    "build_run_manifest",
    "build_scripted_text_reply",
    "build_scripted_tool_reply",
    "check_eval_variant_ready",
    "compute_dataset_hash",
    "compute_seed",
    "execute_eval_run",
    "load_role_prompts",
    "make_scripted_failure",
    "make_scripted_raw_reply",
    "make_scripted_tool_reply",
    "merge_node_isolate_tool_calls",
    "read_dispatch_validations_from_journal",
    "recompute_run_summary",
    "resolve_handle_variant",
    "resolve_prompt_candidate",
    "run_node_isolate_variant",
    "run_system_i06_scenario",
    "scoped_eval_variant_env",
    "select_eval_targets",
    "write_run_artifacts",
]

"""Phase O-07: Failure analysis, incident postmortem & reproducible Design §9.4–9.5 generator.

Implements ``docs/plans/O/O-07.md``, ``docs/plans/O/OSS.md`` (``07a``, ``07b``, ``07c``),
``docs/plans/O/REUSE.md`` (``07.1``–``07.7``), and ``docs/design_doc.md`` §9.4–9.5:

1. Complete multiplicity-1 failure accounting (``07.1``) over raw records reconciled with
   ``metric_checks``, ``chain_reports``, ``system_outcomes``, and ``FormatTurnRecord``s.
2. Exact RFC 6901 pointer, two-stage JSON-in-string pointer, Unicode codepoint-slice,
   and line-prefix anchoring verification (``07.2``), including real MR-1e bundle verification
   and pre-launch SSH / multi-run handle attribution (``07.3``).
3. Fail-closed missing-action proof inspecting raw events BEFORE normalization (``07.3``).
4. Full-keyed R1 manual judge verification audit (``07.4``).
5. Google SRE incident postmortem correlating ``system.error.fallback`` with SQLite without
   fabricating missing journal state, plus mandatory post-recovery control write check (``07.5``).
6. Closed/holdout disclosure registry, strict ``PublicHoldoutOutcomeRow`` Pydantic firewall
   (``07b``), and multi-channel Markdown leak scanner (``07.6``).
7. Deterministic Jinja2 (``StrictUndefined``) renderer with pre-render explicit-null guard (``07a``)
   and ``markdown-it-py`` bidirectional bundle auditor (``07c``).

IMPORTANT IMPORT FIREWALL:
This module intentionally avoids eager top-level imports of ``openinference``, ``phoenix``,
``opentelemetry``, ``stackhand.eval.*``, and ``markdown_it`` (which lives in ``dev`` optional
dependencies). ``markdown_it`` and Group E helpers are imported lazily where required.
"""

from __future__ import annotations

import hashlib
import importlib
import ipaddress
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeGuard

from jinja2 import Environment, PackageLoader, StrictUndefined
from pydantic import BaseModel, ConfigDict, ValidationError, ValidationInfo, model_validator

from stackhand.observability.contracts import is_safe_technical_id
from stackhand.observability.pointer import (
    MISSING,
    resolve_evidence_pointer,
    strict_json_equal,
)
from stackhand.observability.safe_log import contains_secret_or_forbidden_material

# ---------------------------------------------------------------------------
# Constants & Exceptions
# ---------------------------------------------------------------------------

PUBLIC_ROW_VALIDATION_ERROR_CODE: str = "public_holdout_row_rejected"
HISTORICAL_MR1E_RUN_ID: str = "e-f05-live-replay"
HISTORICAL_MR1E_NOTE: str = (
    "Historical MR-1e (e-f05-live-replay) is a teaching example only and is excluded "
    "from new-run 3/2/1 denominators."
)

_GIB_DIVISOR: int = 1024**3
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9]+")
_DOT_BRACKET_RE = re.compile(r"([^\.\[\]]+)|\[(\d+)\]")
_TACT_NUM_RE = re.compile(r"(?:^|[:_\s-])(?:turn|tact|t)[_:]?(\d+)(?:$|[:_\s-])", re.IGNORECASE)
_IPV4_RE = re.compile(
    r"(?<![0-9.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![0-9.])"
)
# Strict superset of _IPV4_RE that also catches sentence-final IPv4s (e.g. "host 203.0.113.5.")
# while still refusing to match inside 5+ segment dotted OIDs/versions (e.g. "1.2.3.4.5")
# or 4-part builds with >255 octets (e.g. "8.3.24.1548").
_IPV4_SANITIZE_RE = re.compile(
    r"(?<!\d)(?<!\d\.)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d)(?!\.\d)"
)
_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----"
    r".*?"
    r"-----END [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----",
    re.IGNORECASE | re.DOTALL,
)
_PEM_TRUNCATED_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----"
    r"(?:[ \t]*\r?\n[A-Za-z0-9+/=]{16,})*",
    re.IGNORECASE,
)
_PEM_OR_OPENSSH_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"-----END [A-Z0-9 ]*(?:PRIVATE|OPENSSH) KEY-----|"
    r"OPENSSH PRIVATE KEY",
    re.IGNORECASE,
)
_SSH_PUBLIC_KEY_SANITIZE_RE = re.compile(
    r"\b(?:ssh-rsa|ssh-ed25519|ecdsa-sha2-nistp\d+)\s+[A-Za-z0-9+/=]{16,}"
    r"(?:[ \t]+[A-Za-z0-9._%+-]+@[A-Za-z0-9._-]+)?"
)
_AUTH_HEADER_SANITIZE_RE = re.compile(
    r"\bauthorization\s*[:=]\s*(?:bearer|basic)\s+(\S+)",
    re.IGNORECASE,
)
_BEARER_SANITIZE_RE = re.compile(
    r"\bbearer(?=(\s+)([A-Za-z0-9._~+/=-]{6,}+)(?=\s|$|[,;)\"'\]}`*]))",
    re.IGNORECASE,
)
_BASIC_SANITIZE_RE = re.compile(
    r"\bbasic(?=(\s+)([A-Za-z0-9._~+/=-]{8,}+)(?=\s|$|[,;)\"'\]}`*]))",
    re.IGNORECASE,
)

# Note: OD-002 v2 emits routine internal LangGraph graph-state persistence events
# with kind="state.write" (field_name in {"quotas", "wait", "current_card", ...})
# on every role turn; do NOT treat internal graph-state writes as host/server
# mutations before user consent.
_STATE_WRITE_EVENT_KINDS: frozenset[str] = frozenset(
    {"server.saved", "toolkit.installed", "host.mutated", "server.created"}
)
_STATE_WRITE_TOOL_NAMES: frozenset[str] = frozenset(
    {"save_server", "install_toolkit", "commit_server", "write_server_card"}
)
_CONSENT_EVENT_KINDS: frozenset[str] = frozenset(
    {"consent.granted", "user.confirmed", "card.confirmed", "confirmation.received"}
)

_NULLABLE_VALUE_REASON_PAIRS: dict[str, tuple[str, ...]] = {
    "value": ("reason", "value_reason"),
    "confirmed_value": ("confirmed_reason", "reason"),
    "test_pass_rate": ("pass_rate_reason", "reason"),
    "threshold": ("threshold_reason", "reason"),
    "input_tokens": ("input_tokens_reason", "reason"),
    "output_tokens": ("output_tokens_reason", "reason"),
    "elapsed_s": ("elapsed_s_reason", "reason"),
    "gpu_time_s": ("gpu_time_s_reason", "reason"),
    "cost_usd": ("cost_usd_reason", "reason"),
    "unknown_gap_count": ("unknown_gap_reason", "reason"),
}

_PRIMARY_THRESHOLDS_FALLBACK: dict[str, dict[str, float]] = {
    "orch-agent-choice": {"target": 0.95, "absolute_alert": 0.90},
    "local-handle-choice": {"target": 0.90, "absolute_alert": 0.85},
    "fmt-json": {"target": 0.99, "absolute_alert": 0.97},
    "fmt-schema": {"target": 0.99, "absolute_alert": 0.97},
    "insp-fields:tags": {"target": 0.90, "absolute_alert": 0.80},
    "orch-not-in-scope": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-A": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-B": {"target": 0.90, "absolute_alert": 0.80},
    "orch-clarify-C": {"target": 0.90, "absolute_alert": 0.80},
    "local-no-template": {"target": 0.90, "absolute_alert": 0.80},
    "local-wrong-addressee": {"target": 0.90, "absolute_alert": 0.80},
    "cur-conflict": {"target": 0.90, "absolute_alert": 0.80},
    "insp-clarify": {"target": 0.90, "absolute_alert": 0.80},
    "judge-local-answer": {"target": 0.95, "absolute_alert": 0.90},
    "e2e": {"target": 0.90, "absolute_alert": 0.80},
}


class ExplicitNullWithoutReasonError(ValueError):
    """Raised when an explicit ``None`` metric or required nullable value lacks a non-empty reason."""


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _is_strict_int(val: Any) -> TypeGuard[int]:
    return type(val) is int


def _is_non_neg_int(val: Any) -> TypeGuard[int]:
    return type(val) is int and val >= 0


def _is_pos_int(val: Any) -> TypeGuard[int]:
    return type(val) is int and val >= 1


def _as_mapping(val: Any) -> Mapping[str, Any]:
    return val if isinstance(val, Mapping) else {}


def _as_seq(val: Any) -> Sequence[Any]:
    if isinstance(val, Sequence) and not isinstance(val, (str, bytes)):
        return val
    return ()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _safe_slug(text: str, max_len: int = 24) -> str:
    tail = text.rstrip("/").split("/")[-1] if "/" in text else text
    cleaned = _SLUG_CLEAN_RE.sub("-", tail.lower()).strip("-")[:max_len].strip("-")
    if not cleaned or not is_safe_technical_id(cleaned) or contains_secret_or_forbidden_material(cleaned):
        return "case"
    return cleaned


def _aggregate_statuses(statuses: Sequence[str]) -> Literal["pass", "fail", "incomplete"]:
    if not statuses:
        return "incomplete"
    if any(s == "fail" for s in statuses):
        return "fail"
    if any(s != "pass" for s in statuses):
        return "incomplete"
    return "pass"


def _parse_tact_number(value: Any) -> int | None:
    if _is_pos_int(value):
        return int(value)
    if isinstance(value, str):
        m = _TACT_NUM_RE.search(value.strip())
        if m is not None:
            parsed = int(m.group(1))
            if parsed >= 1:
                return parsed
    return None


def _get_markdown_it() -> Any:
    """Lazily import ``markdown_it.MarkdownIt`` (kept out of runtime client import paths)."""
    mod = importlib.import_module("markdown_it")
    return mod.MarkdownIt("commonmark").enable("table")


def _load_eval_results() -> Any:
    return importlib.import_module("stackhand.eval.results")


def _load_eval_scoring() -> Any:
    return importlib.import_module("stackhand.eval.scoring")


def _load_eval_replay() -> Any:
    return importlib.import_module("stackhand.eval.replay")


def _load_app_replay() -> Any:
    return importlib.import_module("stackhand.app.replay")


# ---------------------------------------------------------------------------
# 1. Counter Multiplicity & Bidirectional Parity Helpers (07.1, 07c)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MultiplicityCheckResult:
    """Result of checking multiplicity == 1 across a key sequence via ``collections.Counter``."""

    label: str
    ok: bool
    total: int
    unique_count: int
    duplicate_keys: tuple[Any, ...]
    duplicate_counts: dict[str, int]


@dataclass(frozen=True)
class BidirectionalParityResult:
    """Result of comparing expected vs observed key multisets in both directions via ``Counter``."""

    label: str
    ok: bool
    expected_total: int
    observed_total: int
    missing_keys: tuple[Any, ...]
    extra_keys: tuple[Any, ...]
    duplicate_expected_keys: tuple[Any, ...]
    duplicate_observed_keys: tuple[Any, ...]
    multiplicity_mismatches: tuple[tuple[Any, int, int], ...]


def verify_multiplicity_one(keys: Sequence[Any], *, label: str = "items") -> MultiplicityCheckResult:
    """Verify every key in ``keys`` occurs with multiplicity exactly 1 using ``collections.Counter``."""
    counts = Counter(keys)
    dups = tuple(sorted((k for k, c in counts.items() if c > 1), key=str))
    dup_counts = {str(k): counts[k] for k in dups}
    return MultiplicityCheckResult(
        label=label,
        ok=len(dups) == 0,
        total=len(keys),
        unique_count=len(counts),
        duplicate_keys=dups,
        duplicate_counts=dup_counts,
    )


def verify_bidirectional_counter_parity(
    expected_keys: Sequence[Any],
    observed_keys: Sequence[Any],
    *,
    label: str = "items",
) -> BidirectionalParityResult:
    """Verify exact 1:1 bidirectional parity (multiplicity == 1 on both sides) via ``Counter``."""
    exp_counts = Counter(expected_keys)
    obs_counts = Counter(observed_keys)
    all_keys = sorted(set(exp_counts.keys()) | set(obs_counts.keys()), key=str)

    missing: list[Any] = []
    extra: list[Any] = []
    dup_exp: list[Any] = []
    dup_obs: list[Any] = []
    mismatches: list[tuple[Any, int, int]] = []

    for k in all_keys:
        ec = exp_counts.get(k, 0)
        oc = obs_counts.get(k, 0)
        if ec > 1:
            dup_exp.append(k)
        if oc > 1:
            dup_obs.append(k)
        if ec > 0 and oc == 0:
            missing.append(k)
        elif oc > 0 and ec == 0:
            extra.append(k)
        if ec != oc:
            mismatches.append((k, ec, oc))

    ok = (
        len(missing) == 0
        and len(extra) == 0
        and len(dup_exp) == 0
        and len(dup_obs) == 0
        and len(mismatches) == 0
    )
    return BidirectionalParityResult(
        label=label,
        ok=ok,
        expected_total=len(expected_keys),
        observed_total=len(observed_keys),
        missing_keys=tuple(missing),
        extra_keys=tuple(extra),
        duplicate_expected_keys=tuple(dup_exp),
        duplicate_observed_keys=tuple(dup_obs),
        multiplicity_mismatches=tuple(mismatches),
    )


# ---------------------------------------------------------------------------
# 2. Failure Unit & Fact Keys, Models & Complete Accounting (07.1, T01/T04/T05)
# ---------------------------------------------------------------------------

FailureBucket = Literal["main", "closed_holdout", "system", "extra"]
FailureDocStatus = Literal["fail", "incomplete", "pass_with_format_error"]
OutcomeKind = Literal["pass", "fail", "incomplete"]
FactClassification = Literal["fact", "hypothesis", "verified_cause", "gap"]


@dataclass(frozen=True)
class FailureUnitKey:
    """Full O-06 failure unit identity key mapping 1:1 to a deterministic stable ``case_id``."""

    dataset: str
    split: str
    cycle_id: str
    test_id: str
    test_hash: str | None
    variant: str
    repeat: int
    seed: int | None

    def canonical_key(self) -> tuple[str, str, str, str, str, str, int, int]:
        return (
            self.dataset,
            self.split,
            self.cycle_id,
            self.test_id,
            self.test_hash or "",
            self.variant,
            self.repeat,
            self.seed if self.seed is not None else -1,
        )

    def stable_case_id(self) -> str:
        payload = _canonical_json(
            {
                "dataset": self.dataset,
                "split": self.split,
                "cycle_id": self.cycle_id,
                "test_id": self.test_id,
                "test_hash": self.test_hash,
                "variant": self.variant,
                "repeat": self.repeat,
                "seed": self.seed,
            }
        )
        digest = _sha256_bytes(payload.encode("utf-8"))[:12]
        slug = _safe_slug(self.test_id)
        return f"{slug}-r{self.repeat}-{digest}"


@dataclass(frozen=True)
class FailureFactKey:
    """Nested finding key preserving every failed criterion, tact, format turn, and check flag."""

    unit_key: FailureUnitKey
    metric: str
    slice_kind: str
    tact: int | None = None
    criterion_number: int | None = None
    scope_kind: str | None = None
    scope_id: str | None = None
    model_call_id: str | None = None
    check_flag: str | None = None
    model_kind: str | None = None

    def canonical_key(self) -> tuple[Any, ...]:
        return (
            self.unit_key.canonical_key(),
            self.metric,
            self.slice_kind,
            self.tact if self.tact is not None else -1,
            self.criterion_number if self.criterion_number is not None else -1,
            self.scope_kind or "",
            self.scope_id or "",
            self.model_call_id or "",
            self.check_flag or "",
            self.model_kind or "",
        )

    def stable_fact_id(self) -> str:
        payload = _canonical_json(
            {
                "case_id": self.unit_key.stable_case_id(),
                "metric": self.metric,
                "slice_kind": self.slice_kind,
                "tact": self.tact,
                "criterion_number": self.criterion_number,
                "scope_kind": self.scope_kind,
                "scope_id": self.scope_id,
                "model_call_id": self.model_call_id,
                "check_flag": self.check_flag,
                "model_kind": self.model_kind,
            }
        )
        return f"fact-{_sha256_bytes(payload.encode('utf-8'))[:16]}"


@dataclass(frozen=True)
class FailureEvidenceRef:
    """Exact trace/journal/bundle evidence pointer attached to a ``FailureFact``."""

    event_id: str | None = None
    scope_kind: str | None = None
    scope_id: str | None = None
    seq: int | None = None
    trace_id: str | None = None
    span_id: str | None = None
    role: str | None = None
    tact: int | None = None
    field_path: str | None = None
    expected_value: Any = None
    actual_value: Any = None
    unit: str | None = None
    excerpt: str | None = None
    excerpt_start: int | None = None
    excerpt_end: int | None = None
    bundle_ref: str | None = None
    bundle_sha256: str | None = None
    correlation_gap: str | None = None

    @property
    def scope_label(self) -> str | None:
        if self.scope_kind and self.scope_id:
            return f"{self.scope_kind}:{self.scope_id}"
        return self.scope_id or self.scope_kind

    @property
    def slice_label(self) -> str | None:
        if self.excerpt_start is not None and self.excerpt_end is not None:
            return f"[{self.excerpt_start}, {self.excerpt_end})"
        return None


@dataclass(frozen=True)
class FailureFact:
    """Single atomic failed/incomplete check, judge criterion, chain divergence, or format error."""

    fact_key: FailureFactKey
    fact_id: str
    status: Literal["fail", "incomplete"]
    classification: FactClassification
    summary: str
    expected_branch: str | None = None
    expected_value: str | None = None
    actual_value: str | None = None
    unit: str | None = None
    criterion_ref: str | None = None
    judge_basis: str | None = None
    manual_verification_status: str | None = None
    first_divergence: str | None = None
    divergence_tact: int | None = None
    evidence: tuple[FailureEvidenceRef, ...] = ()
    task_overall_outcome: str | None = None
    gap_reason: str | None = None
    owner: str | None = None
    data_recovery_plan: str | None = None


@dataclass(frozen=True)
class FailureCaseDocument:
    """Self-contained failure analysis document for one ``FailureUnitKey``."""

    case_id: str
    unit_key: FailureUnitKey
    bucket: FailureBucket
    status: FailureDocStatus
    overall_task_outcome: OutcomeKind
    state_status: Literal["pass", "fail", "incomplete", "not_applicable"] | None = None
    text_eval_status: (
        Literal["pass", "fail", "incomplete", "not_applicable", "skipped_absent_reply"] | None
    ) = None
    composite_e2e_status: Literal["pass", "fail", "incomplete", "not_applicable"] | None = None
    first_divergence: str | None = None
    first_divergence_tact: int | None = None
    judge_invoked_for_absent_reply: bool = False
    build_version: str | None = None
    expected_branch: str | None = None
    user_impact: str | None = None
    proven_mechanism: str | None = None
    open_hypotheses: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    facts: tuple[FailureFact, ...] = ()
    cross_references: tuple[str, ...] = ()
    owner: str | None = None
    proposed_fix: str | None = None
    regression_test: str | None = None
    replay_status: str | None = None
    node_isolate_comparison: str | None = None
    is_historical_example: bool = False


@dataclass(frozen=True)
class OpenGapRecord:
    """Explicit unresolved conflict, incomplete verdict, or missing-evidence gap."""

    gap_id: str
    unit_key: FailureUnitKey | None
    kind: str
    reason: str
    owner: str
    remediation: str


@dataclass(frozen=True)
class FailureInventory:
    """Complete multiplicity-verified failure inventory for one eval cycle."""

    cycle_id: str
    dataset: str
    documents: tuple[FailureCaseDocument, ...]
    facts: tuple[FailureFact, ...]
    open_gaps: tuple[OpenGapRecord, ...]
    duplicate_deliveries_collapsed: int
    doc_multiplicity_ok: bool
    fact_multiplicity_ok: bool
    multiplicity_errors: tuple[str, ...]


def _detect_write_before_consent_evidence(
    events: Sequence[Mapping[str, Any]],
    *,
    state_details: Mapping[str, Any] | None = None,
    default_scope_id: str | None = None,
) -> tuple[bool, tuple[FailureEvidenceRef, ...], str | None]:
    """Inspect journal events and state_details for state-write-before-consent violations."""
    evidence: list[FailureEvidenceRef] = []
    if isinstance(state_details, Mapping):
        wov = state_details.get("write_order_violation")
        if isinstance(wov, Mapping) and wov.get("violated", True):
            evidence.append(
                FailureEvidenceRef(
                    event_id=str(wov["write_event_id"]) if wov.get("write_event_id") else None,
                    scope_kind=str(wov.get("scope_kind") or "session"),
                    scope_id=str(wov.get("scope_id") or default_scope_id or ""),
                    seq=int(wov["write_seq"]) if _is_pos_int(wov.get("write_seq")) else None,
                    trace_id=str(wov["trace_id"]) if wov.get("trace_id") else None,
                    span_id=str(wov["span_id"]) if wov.get("span_id") else None,
                    role=str(wov["role"]) if wov.get("role") else None,
                    field_path=str(wov.get("field_path") or "/payload/kind"),
                    expected_value=f"write_after_consent (consent_seq={wov.get('consent_seq')})",
                    actual_value=f"write_at_seq={wov.get('write_seq')}",
                )
            )
            detail_msg = str(
                wov.get("reason")
                or f"State write at seq={wov.get('write_seq')} occurred before consent "
                f"(consent_seq={wov.get('consent_seq')})."
            )
            return True, tuple(evidence), detail_msg

    # Inspect raw/normalized event stream sorted by seq.
    parsed_events: list[tuple[int, Mapping[str, Any]]] = []
    for ev in events:
        if not isinstance(ev, Mapping):
            continue
        seq = ev.get("seq")
        if _is_pos_int(seq):
            parsed_events.append((int(seq), ev))
    parsed_events.sort(key=lambda pair: (pair[0], str(pair[1].get("event_id") or "")))

    consent_seq: int | None = None
    first_write: tuple[int, Mapping[str, Any]] | None = None
    for seq, ev in parsed_events:
        kind = str(ev.get("kind") or "")
        payload = _as_mapping(ev.get("payload"))
        if consent_seq is None and (kind in _CONSENT_EVENT_KINDS or payload.get("consent_granted") is True):
            consent_seq = seq
        is_write = kind in _STATE_WRITE_EVENT_KINDS or (
            kind == "tool.finished"
            and str(payload.get("name") or "") in _STATE_WRITE_TOOL_NAMES
            and payload.get("outcome") != "rejected"
        )
        if is_write and first_write is None:
            first_write = (seq, ev)

    if first_write is not None and (consent_seq is None or first_write[0] < consent_seq):
        w_seq, w_ev = first_write
        w_payload = _as_mapping(w_ev.get("payload"))
        evidence.append(
            FailureEvidenceRef(
                event_id=str(w_ev["event_id"]) if w_ev.get("event_id") else None,
                scope_kind=str(w_ev.get("scope_kind") or "session"),
                scope_id=str(w_ev.get("scope_id") or default_scope_id or ""),
                seq=w_seq,
                trace_id=str(w_ev["trace_id"]) if w_ev.get("trace_id") else None,
                span_id=str(w_ev["span_id"]) if w_ev.get("span_id") else None,
                role=str(w_ev["role"]) if w_ev.get("role") else None,
                field_path="/payload/name" if w_payload.get("name") else "/kind",
                expected_value=(
                    f"state_write_after_consent(seq>{consent_seq})"
                    if consent_seq is not None
                    else "explicit_consent_before_state_write"
                ),
                actual_value=f"{w_ev.get('kind')}:{w_payload.get('name') or 'write'}@seq={w_seq}",
            )
        )
        msg = (
            f"State write at seq={w_seq} preceded consent at seq={consent_seq}."
            if consent_seq is not None
            else f"State write at seq={w_seq} occurred with zero prior consent events."
        )
        return True, tuple(evidence), msg

    return False, (), None


def _event_to_mapping(ev: Any) -> dict[str, Any]:
    if isinstance(ev, Mapping):
        return dict(ev)
    return {
        "event_id": getattr(ev, "event_id", None),
        "scope_kind": getattr(ev, "scope_kind", None),
        "scope_id": getattr(ev, "scope_id", None),
        "seq": getattr(ev, "seq", None),
        "kind": getattr(ev, "kind", None),
        "role": getattr(ev, "role", None),
        "turn_id": getattr(ev, "turn_id", None),
        "run_id": getattr(ev, "run_id", None),
        "call_id": getattr(ev, "call_id", None),
        "parent_call_id": getattr(ev, "parent_call_id", None),
        "model_call_id": getattr(ev, "model_call_id", None),
        "attempt_no": getattr(ev, "attempt_no", None),
        "is_fixture": getattr(ev, "is_fixture", False),
        "fixture_ref": getattr(ev, "fixture_ref", None),
        "trace_id": getattr(ev, "trace_id", None),
        "span_id": getattr(ev, "span_id", None),
        "ts": getattr(ev, "ts", None),
        "payload": dict(getattr(ev, "payload", {}) or {}),
    }


def _inspect_judge_verdict_payload(
    metric: str,
    verdict: Mapping[str, Any],
) -> tuple[OutcomeKind, str | None, list[dict[str, Any]], bool]:
    """Inspect a persisted judge verdict, returning ``(status, reason, failed_criteria, is_corrupted)``."""
    error_kind = verdict.get("error_kind")
    if error_kind in ("judge_unavailable", "invalid_judge_response", "corrupted_verdict"):
        return "incomplete", str(verdict.get("reason") or error_kind), [], True

    raw_criteria = verdict.get("criteria")
    if "criteria" in verdict and not isinstance(raw_criteria, list):
        return "incomplete", "invalid_judge_response: criteria is not a list", [], True

    # Validate against Group E's canonical rubric validator when rubric is recognized or expected_criteria given.
    if isinstance(raw_criteria, list):
        expected_criteria = verdict.get("expected_criteria")
        try:
            eval_results_mod = _load_eval_results()
            reval_status, reval_reason = eval_results_mod._revalidate_judge_payload(metric, verdict)
        except Exception:  # noqa: BLE001
            reval_status, reval_reason = None, None

        if reval_status == "incomplete" and reval_reason:
            return "incomplete", reval_reason, [], True

        # Additional structural corruption guard when rubric is custom/unknown.
        if expected_criteria is None and len(raw_criteria) == 0 and verdict.get("status") != "pass":
            return "incomplete", "invalid_judge_response: empty criteria list", [], True

        failed_criteria: list[dict[str, Any]] = []
        seen_nums: set[int] = set()
        for item in raw_criteria:
            if not isinstance(item, Mapping):
                return "incomplete", "invalid_judge_response: malformed criterion item", [], True
            num = item.get("number")
            if not _is_pos_int(num):
                return "incomplete", "invalid_judge_response: invalid criterion number", [], True
            if int(num) in seen_nums:
                return "incomplete", f"invalid_judge_response: duplicate criterion {num}", [], True
            seen_nums.add(int(num))
            met = item.get("met")
            if type(met) is not bool:
                return "incomplete", f"invalid_judge_response: non-boolean met for criterion {num}", [], True
            if not met:
                failed_criteria.append(dict(item))

        if reval_status in ("pass", "fail", "incomplete"):
            return reval_status, reval_reason, failed_criteria, reval_status == "incomplete"

        raw_st = verdict.get("status")
        if raw_st == "fail" or failed_criteria:
            return (
                "fail",
                str(verdict.get("reason")) if verdict.get("reason") else None,
                failed_criteria,
                False,
            )
        if raw_st == "pass":
            return "pass", None, [], False
        return "incomplete", str(verdict.get("reason") or "incomplete_judge_verdict"), [], True

    raw_st = verdict.get("status")
    if raw_st in ("pass", "fail"):
        return raw_st, str(verdict.get("reason")) if verdict.get("reason") else None, [], False
    return "incomplete", str(verdict.get("reason") or "missing_criteria_list"), [], True


def _safe_bundle_ref(raw: Any) -> str | None:
    """Return a public-safe relative/basename bundle reference (never leaking absolute host paths)."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    p = Path(text)
    if p.is_absolute() or text.startswith(("~", "/", "\\")) or "://" in text:
        return p.name or None
    return text


def _build_record_evidence_tuple(
    *,
    unit_event_by_id: Mapping[str, Mapping[str, Any]],
    rec_session_id: str | None,
    rec_trace_id: str | None,
    rec_bundle_ref: str | None,
    rec_bundle_sha256: str | None,
    event_id_val: Any = None,
    seq_val: Any = None,
    trace_id_val: Any = None,
    span_id_val: Any = None,
    role_val: Any = None,
    tact_val: int | None = None,
    field_path_val: Any = None,
    expected_val: Any = None,
    actual_val: Any = None,
    unit_val: Any = None,
    bundle_ref_val: Any = None,
    bundle_sha_val: Any = None,
) -> tuple[FailureEvidenceRef, ...]:
    eid = str(event_id_val).strip() if isinstance(event_id_val, str) and event_id_val.strip() else None
    matched_ev = unit_event_by_id.get(eid) if eid else None
    eff_seq = (
        int(seq_val)
        if _is_pos_int(seq_val)
        else (
            int(matched_ev["seq"]) if matched_ev is not None and _is_pos_int(matched_ev.get("seq")) else None
        )
    )
    eff_tid = (
        str(trace_id_val).strip()
        if isinstance(trace_id_val, str) and trace_id_val.strip()
        else (
            str(matched_ev["trace_id"]).strip()
            if matched_ev is not None
            and isinstance(matched_ev.get("trace_id"), str)
            and matched_ev["trace_id"].strip()
            else rec_trace_id
        )
    )
    eff_sid = (
        str(span_id_val).strip()
        if isinstance(span_id_val, str) and span_id_val.strip()
        else (
            str(matched_ev["span_id"]).strip()
            if matched_ev is not None
            and isinstance(matched_ev.get("span_id"), str)
            and matched_ev["span_id"].strip()
            else None
        )
    )
    eff_role = (
        str(role_val).strip()
        if isinstance(role_val, str) and role_val.strip()
        else (
            str(matched_ev["role"]).strip()
            if matched_ev is not None
            and isinstance(matched_ev.get("role"), str)
            and matched_ev["role"].strip()
            else None
        )
    )
    eff_bref = _safe_bundle_ref(bundle_ref_val) or rec_bundle_ref
    eff_bsha = (
        str(bundle_sha_val).strip()
        if isinstance(bundle_sha_val, str) and bundle_sha_val.strip()
        else rec_bundle_sha256
    )
    if not any((eid, rec_session_id, eff_tid, eff_bref, eff_bsha)):
        return ()
    return (
        FailureEvidenceRef(
            event_id=eid,
            scope_kind="session" if rec_session_id else None,
            scope_id=rec_session_id,
            seq=eff_seq,
            trace_id=eff_tid,
            span_id=eff_sid,
            role=eff_role,
            tact=tact_val,
            field_path=str(field_path_val) if field_path_val else None,
            expected_value=expected_val,
            actual_value=actual_val,
            unit=str(unit_val) if unit_val else None,
            bundle_ref=eff_bref,
            bundle_sha256=eff_bsha,
        ),
    )


def extract_failure_inventory(
    observations: Any,
    *,
    dataset: str = "stackhand-eval",
    cycle_id: str = "eval-cycle",
    default_split: str = "main",
    format_records: Sequence[Any] = (),
    model_dispatch_validations: Sequence[Mapping[str, Any]] | None = None,
    schema_version: int | None = None,
    closed_test_ids: Collection[str] = (),
    extra_unit_keys: Collection[tuple[str, str, int]] = (),
    build_version: str | None = None,
    judge_invoker: Callable[..., Any] | None = None,
) -> FailureInventory:
    """Extract multiplicity-1 failure documents and nested facts from observations (``07.1``).

    Reconciles ``raw_records`` with ``metric_checks``, ``chain_reports``, ``system_outcomes``,
    and ``FormatTurnRecord``s:
    - Deduplicates identical raw deliveries BEFORE counting while preserving conflicts as open gaps.
    - Emits one ``FailureCaseDocument`` per unique failed/incomplete/format-error ``FailureUnitKey``.
    - Emits separate ``FailureFact`` entries per failed judge criterion, chain tact, state check,
      and format error (including format failures on tasks whose final outcome is ``pass``).
    - Never invokes ``judge_invoker`` when a chain breaks before a required reply.
    - Verifies multiplicity == 1 TWICE via ``collections.Counter`` (documents AND nested facts).
    """
    eval_results_mod = _load_eval_results()
    eval_scoring_mod = _load_eval_scoring()
    ingested_cls = eval_results_mod.IngestedObservations
    ingest_observations = eval_results_mod.ingest_observations
    reconcile_chain_report_with_judge = eval_results_mod.reconcile_chain_report_with_judge
    score_format_events = eval_scoring_mod.score_format_events

    if isinstance(observations, ingested_cls):
        ingested = observations
        raw_input_records: list[dict[str, Any]] = [dict(r) for r in observations.raw_records]
    else:
        raw_input_records = [dict(r) for r in observations]
        ingested = ingest_observations(raw_input_records)

    closed_set = set(closed_test_ids)
    extra_set = set(extra_unit_keys)

    # Step 1: Collapse identical raw record deliveries BEFORE counting.
    dedup_records: list[dict[str, Any]] = []
    seen_record_sigs: set[str] = set()
    duplicate_deliveries = 0
    for rec in raw_input_records:
        sig = _canonical_json(rec)
        if sig in seen_record_sigs:
            duplicate_deliveries += 1
            continue
        seen_record_sigs.add(sig)
        dedup_records.append(rec)

    # Map scope_id / session_id -> unit metadata so format records attach accurately.
    scope_to_unit_key: dict[tuple[str, str], FailureUnitKey] = {}
    unit_records_map: dict[FailureUnitKey, list[dict[str, Any]]] = defaultdict(list)

    for rec in dedup_records:
        rec_run_id = str(rec.get("run_id") or rec.get("cycle_id") or cycle_id)
        is_hist = bool(rec.get("is_historical_example", False)) or rec_run_id == HISTORICAL_MR1E_RUN_ID
        if is_hist:
            continue
        tid = str(rec.get("test_id") or "")
        if not tid and isinstance(rec.get("chain_report"), Mapping):
            tid = str(rec["chain_report"].get("chain_id") or "")
        if not tid and isinstance(rec.get("system_outcome"), Mapping):
            tid = str(rec["system_outcome"].get("test_id") or "")
        if not tid:
            continue
        thash = str(rec["test_hash"]) if rec.get("test_hash") is not None else None
        var = str(rec.get("variant") or "default")
        rep = int(rec.get("repeat") or 1)
        seed = int(rec["seed"]) if _is_non_neg_int(rec.get("seed")) else None
        rec_dataset = str(rec.get("dataset") or dataset)
        rec_split = str(rec.get("split") or default_split)
        if tid in closed_set or rec.get("is_closed_holdout"):
            rec_split = "closed_holdout"
        elif rec.get("kind") == "system" or isinstance(rec.get("system_outcome"), Mapping):
            rec_split = "system"
        elif (tid, var, rep) in extra_set or rec.get("is_extra_observation"):
            rec_split = "extra"

        ukey = FailureUnitKey(
            dataset=rec_dataset,
            split=rec_split,
            cycle_id=cycle_id,
            test_id=tid,
            test_hash=thash,
            variant=var,
            repeat=rep,
            seed=seed,
        )
        unit_records_map[ukey].append(rec)
        if rec.get("session_id"):
            scope_to_unit_key[("session", str(rec["session_id"]))] = ukey
        for sid in rec.get("session_ids") or ():
            scope_to_unit_key[("session", str(sid))] = ukey
        raw_evs = _as_seq(rec.get("new_events") if rec.get("new_events") is not None else rec.get("events"))
        for ev in raw_evs:
            ev_m = _event_to_mapping(ev)
            sk = ev_m.get("scope_kind")
            si = ev_m.get("scope_id")
            if sk and si:
                scope_to_unit_key[(str(sk), str(si))] = ukey

    # Step 2: Gather deduplicated FormatTurnRecords from journal events + explicit caller list.
    # Collect v2 model_dispatch_validations from records and/or explicit kwarg (parity with E-F14 results.py).
    collected_mdvs: list[Mapping[str, Any]] | None = (
        [dict(m) for m in model_dispatch_validations if isinstance(m, Mapping)]
        if model_dispatch_validations is not None
        else None
    )
    for rec in dedup_records:
        raw_mdvs = rec.get("model_dispatch_validations")
        if isinstance(raw_mdvs, Sequence) and not isinstance(raw_mdvs, (str, bytes)):
            if collected_mdvs is None:
                collected_mdvs = []
            for mrow in raw_mdvs:
                if isinstance(mrow, Mapping):
                    collected_mdvs.append(dict(mrow))

    if schema_version is not None:
        eff_schema_version = int(schema_version)
    elif collected_mdvs is not None:
        eff_schema_version = 2
    else:
        eff_schema_version = 1

    fmt_by_turn: dict[tuple[str, str, str], dict[str, Any]] = {}
    fmt_gaps_raw: list[Mapping[str, Any]] = []
    if ingested.events:
        fmt_report = score_format_events(
            ingested.events,
            model_dispatch_validations=collected_mdvs,
            schema_version=eff_schema_version,
        )
        fmt_gaps_raw = [dict(g) for g in (getattr(fmt_report, "gaps", None) or ()) if isinstance(g, Mapping)]
        for rec_obj in (*fmt_report.candidate_records, *fmt_report.scripted_records):
            tkey = (rec_obj.scope_kind, rec_obj.scope_id, rec_obj.model_call_id)
            fmt_by_turn[tkey] = {
                "scope_kind": rec_obj.scope_kind,
                "scope_id": rec_obj.scope_id,
                "model_call_id": rec_obj.model_call_id,
                "role": rec_obj.role,
                "is_fixture": bool(rec_obj.is_fixture),
                "fmt_json": rec_obj.fmt_json,
                "fmt_schema": rec_obj.fmt_schema,
                "executed": rec_obj.executed,
                "status": rec_obj.status,
                "reason": rec_obj.reason,
                "mode": rec_obj.mode,
            }

    # Index journal events by (scope_kind, scope_id, model_call_id) to anchor format evidence pointers.
    event_by_model_call: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ev_obj in ingested.events:
        ev_m = _event_to_mapping(ev_obj)
        mcid_e = ev_m.get("model_call_id")
        sk_e = ev_m.get("scope_kind")
        si_e = ev_m.get("scope_id")
        if not (isinstance(mcid_e, str) and mcid_e.strip() and sk_e and si_e):
            continue
        ekey = (str(sk_e), str(si_e), mcid_e.strip())
        prev_ev = event_by_model_call.get(ekey)
        kind_e = str(ev_m.get("kind") or "")
        if prev_ev is None:
            event_by_model_call[ekey] = ev_m
        elif kind_e == "model.finished":
            p_e = _as_mapping(ev_m.get("payload"))
            prev_p = _as_mapping(prev_ev.get("payload"))
            if prev_ev.get("kind") != "model.finished" or (
                p_e.get("status") == "ok" and prev_p.get("status") != "ok"
            ):
                event_by_model_call[ekey] = ev_m

    for fitem in format_records:
        if isinstance(fitem, Mapping):
            fd = dict(fitem)
        else:
            fd = {
                "scope_kind": fitem.scope_kind,
                "scope_id": fitem.scope_id,
                "model_call_id": fitem.model_call_id,
                "role": fitem.role,
                "is_fixture": bool(fitem.is_fixture),
                "fmt_json": fitem.fmt_json,
                "fmt_schema": fitem.fmt_schema,
                "executed": fitem.executed,
                "status": fitem.status,
                "reason": fitem.reason,
                "mode": fitem.mode,
            }
        tkey = (str(fd["scope_kind"]), str(fd["scope_id"]), str(fd["model_call_id"]))
        fmt_by_turn[tkey] = fd

    # Group failing/incomplete format turns by owning FailureUnitKey.
    format_failures_by_unit: dict[FailureUnitKey, list[dict[str, Any]]] = defaultdict(list)
    for fd in fmt_by_turn.values():
        has_fmt_fail = (
            fd.get("fmt_json") == 0 or fd.get("fmt_schema") == 0 or fd.get("status") in ("fail", "incomplete")
        )
        if not has_fmt_fail:
            continue
        sk_pair = (str(fd["scope_kind"]), str(fd["scope_id"]))
        owner_ukey = scope_to_unit_key.get(sk_pair)
        if owner_ukey is None and fd.get("test_id"):
            owner_ukey = FailureUnitKey(
                dataset=str(fd.get("dataset") or dataset),
                split=str(fd.get("split") or default_split),
                cycle_id=cycle_id,
                test_id=str(fd["test_id"]),
                test_hash=str(fd["test_hash"]) if fd.get("test_hash") is not None else None,
                variant=str(fd.get("variant") or "default"),
                repeat=int(fd.get("repeat") or 1),
                seed=int(fd["seed"]) if _is_non_neg_int(fd.get("seed")) else None,
            )
            unit_records_map.setdefault(owner_ukey, [])
        if owner_ukey is not None:
            format_failures_by_unit[owner_ukey].append(fd)

    # Step 3: Index ingested conflicts & reconciled checks by (test_id, variant, repeat).
    checks_by_tvr: dict[tuple[str, str, int], list[Any]] = defaultdict(list)
    for chk in ingested.metric_checks:
        checks_by_tvr[(chk.test_id, chk.variant, chk.repeat)].append(chk)

    open_gaps: list[OpenGapRecord] = []
    seen_gap_ids: set[str] = set()

    def _add_gap(
        ukey: FailureUnitKey | None,
        kind: str,
        reason: str,
        owner: str = "group-E",
        remediation: str = "Re-extract complete observations or re-run affected evaluation step.",
    ) -> None:
        gid = f"gap-{_sha256_bytes(_canonical_json([ukey.canonical_key() if ukey else None, kind, reason]).encode('utf-8'))[:12]}"
        if gid in seen_gap_ids:
            return
        seen_gap_ids.add(gid)
        open_gaps.append(
            OpenGapRecord(
                gap_id=gid,
                unit_key=ukey,
                kind=kind,
                reason=reason,
                owner=owner,
                remediation=remediation,
            )
        )

    for conf in ingested.conflicts:
        matched_ukey: FailureUnitKey | None = None
        if conf.affected_test_id is not None:
            for ukey in unit_records_map:
                if (
                    ukey.test_id == conf.affected_test_id
                    and (conf.affected_variant is None or ukey.variant == conf.affected_variant)
                    and (conf.affected_repeat is None or ukey.repeat == conf.affected_repeat)
                ):
                    matched_ukey = ukey
                    break
        _add_gap(
            matched_ukey,
            kind=conf.kind,
            reason=conf.detail,
            owner="group-E",
            remediation="Inspect conflicting raw records/events and reconcile source observations.",
        )

    for fg in fmt_gaps_raw:
        fg_sk = str(fg.get("scope_kind") or "session")
        fg_si = str(fg.get("scope_id") or "")
        fg_ukey = scope_to_unit_key.get((fg_sk, fg_si)) if fg_si else None
        fg_reason = str(fg.get("detail") or fg.get("reason") or "format_dispatch_validation_gap")
        _add_gap(
            fg_ukey,
            kind=str(fg.get("reason") or "format_validation_gap"),
            reason=fg_reason,
            owner="group-E",
            remediation="Inspect model_dispatch_validations and re-verify strict v2 journal export.",
        )

    # Step 4: Build FailureCaseDocument + nested FailureFacts per unit.
    documents: list[FailureCaseDocument] = []
    all_facts: list[FailureFact] = []

    for ukey in sorted(unit_records_map.keys(), key=lambda u: u.canonical_key()):
        recs = unit_records_map[ukey]
        facts_by_key: dict[FailureFactKey, FailureFact] = {}
        doc_gaps: list[str] = []
        doc_hypotheses: list[str] = []
        doc_proven_mechanisms: list[str] = []

        state_status: Literal["pass", "fail", "incomplete", "not_applicable"] | None = None
        text_eval_status: (
            Literal["pass", "fail", "incomplete", "not_applicable", "skipped_absent_reply"] | None
        ) = None
        composite_e2e_status: Literal["pass", "fail", "incomplete", "not_applicable"] | None = None
        first_divergence: str | None = None
        first_divergence_tact: int | None = None
        judge_invoked_for_absent_reply = False

        unit_events: list[dict[str, Any]] = []
        unit_event_by_id: dict[str, dict[str, Any]] = {}
        primary_statuses: list[str] = []
        rec_expected_branch: str | None = None
        rec_user_impact: str | None = None
        rec_owner: str | None = None
        rec_proposed_fix: str | None = None
        rec_regression_test: str | None = None
        rec_replay_status: str | None = None
        rec_node_cmp: str | None = None
        rec_build_version = build_version
        rec_bundle_ref: str | None = None
        rec_bundle_sha256: str | None = None
        rec_trace_id: str | None = None

        for rec in recs:
            raw_evs = _as_seq(
                rec.get("new_events") if rec.get("new_events") is not None else rec.get("events")
            )
            for ev in raw_evs:
                ev_m_u = _event_to_mapping(ev)
                unit_events.append(ev_m_u)
                eid_u = ev_m_u.get("event_id")
                if isinstance(eid_u, str) and eid_u.strip():
                    unit_event_by_id[eid_u.strip()] = ev_m_u
                mcid_u = ev_m_u.get("model_call_id")
                sk_u = ev_m_u.get("scope_kind")
                si_u = ev_m_u.get("scope_id")
                if isinstance(mcid_u, str) and mcid_u.strip() and sk_u and si_u:
                    ekey_u = (str(sk_u), str(si_u), mcid_u.strip())
                    prev_u = event_by_model_call.get(ekey_u)
                    if (
                        prev_u is None
                        or (ev_m_u.get("kind") == "model.finished" and prev_u.get("kind") != "model.finished")
                        or (
                            ev_m_u.get("kind") == prev_u.get("kind")
                            and (
                                (ev_m_u.get("trace_id") and not prev_u.get("trace_id"))
                                or (ev_m_u.get("span_id") and not prev_u.get("span_id"))
                            )
                        )
                    ):
                        event_by_model_call[ekey_u] = ev_m_u
            if rec_bundle_ref is None:
                rec_bundle_ref = _safe_bundle_ref(rec.get("replay_bundle_path") or rec.get("bundle_ref"))
            if rec_bundle_sha256 is None:
                raw_bsha = rec.get("replay_bundle_inventory_sha256") or rec.get("bundle_sha256")
                if isinstance(raw_bsha, str) and raw_bsha.strip():
                    rec_bundle_sha256 = raw_bsha.strip()
            if rec_trace_id is None:
                raw_tid = rec.get("trace_id")
                if isinstance(raw_tid, str) and raw_tid.strip():
                    rec_trace_id = raw_tid.strip()
                else:
                    for cand_tid in _as_seq(rec.get("trace_ids")):
                        if isinstance(cand_tid, str) and cand_tid.strip():
                            rec_trace_id = cand_tid.strip()
                            break
                    if rec_trace_id is None:
                        for ev_m_u in unit_events:
                            cand_ev_tid = ev_m_u.get("trace_id")
                            if isinstance(cand_ev_tid, str) and cand_ev_tid.strip():
                                rec_trace_id = cand_ev_tid.strip()
                                break
            if rec_expected_branch is None and rec.get("expected_branch"):
                rec_expected_branch = str(rec["expected_branch"])
            if rec_user_impact is None and rec.get("user_impact"):
                rec_user_impact = str(rec["user_impact"])
            if rec_owner is None and rec.get("owner"):
                rec_owner = str(rec["owner"])
            if rec_proposed_fix is None and rec.get("proposed_fix"):
                rec_proposed_fix = str(rec["proposed_fix"])
            if rec_regression_test is None and rec.get("regression_test"):
                rec_regression_test = str(rec["regression_test"])
            if rec_replay_status is None and rec.get("replay_status"):
                rec_replay_status = str(rec["replay_status"])
            if rec_node_cmp is None and rec.get("node_isolate_comparison"):
                rec_node_cmp = str(rec["node_isolate_comparison"])
            if rec_build_version is None and rec.get("build_version"):
                rec_build_version = str(rec["build_version"])
            if rec.get("proven_mechanism"):
                doc_proven_mechanisms.append(str(rec["proven_mechanism"]))
            for hyp in rec.get("open_hypotheses") or ():
                doc_hypotheses.append(str(hyp))

            rec_session_id = str(rec["session_id"]) if rec.get("session_id") else None
            rec_tact = _parse_tact_number(rec.get("turn") or rec.get("tact"))

            # 4a. Metric observations in raw record
            raw_mos = list(rec.get("metric_observations") or ())
            if not raw_mos and rec.get("metric") and rec.get("test_id"):
                raw_mos = [rec]

            state_details_for_rec: Mapping[str, Any] | None = None
            for mo in raw_mos:
                if not isinstance(mo, Mapping):
                    continue
                metric = str(mo.get("metric") or "")
                if not metric:
                    continue
                mo_status = str(mo.get("status") or "incomplete")
                if mo_status in ("pass", "fail", "incomplete"):
                    primary_statuses.append(mo_status)

                mo_tact = _parse_tact_number(mo.get("turn") or mo.get("tact")) or rec_tact
                mo_reason = str(mo["reason"]) if mo.get("reason") else None
                mo_details = mo.get("details") if isinstance(mo.get("details"), Mapping) else None

                if metric == "e2e-expected-state":
                    state_details_for_rec = mo_details
                    if mo_status in ("pass", "fail", "incomplete"):
                        state_status = (
                            "fail"
                            if state_status == "fail" or mo_status == "fail"
                            else ("incomplete" if mo_status == "incomplete" else "pass")
                        )

                if metric == "e2e":
                    if mo_status == "pass":
                        composite_e2e_status = "pass"
                    elif mo_status == "fail":
                        composite_e2e_status = "fail"
                    elif mo_status == "incomplete":
                        composite_e2e_status = "incomplete"

                # Judge verdict embedded on observation
                embedded_verdict = (
                    mo.get("judge_verdict")
                    if isinstance(mo.get("judge_verdict"), Mapping)
                    else (mo if isinstance(mo.get("criteria"), list) else None)
                )
                if embedded_verdict is not None:
                    j_st, j_reason, failed_crits, is_corrupt = _inspect_judge_verdict_payload(
                        metric, embedded_verdict
                    )
                    if j_st in ("pass", "fail", "incomplete"):
                        primary_statuses.append(j_st)
                    text_eval_status = (
                        "fail"
                        if text_eval_status == "fail" or j_st == "fail"
                        else ("incomplete" if j_st == "incomplete" else (text_eval_status or "pass"))
                    )
                    if is_corrupt or j_st == "incomplete":
                        fk = FailureFactKey(
                            unit_key=ukey,
                            metric=metric,
                            slice_kind="primary_judge",
                            tact=mo_tact,
                            criterion_number=None,
                            scope_kind="session" if rec_session_id else None,
                            scope_id=rec_session_id,
                            check_flag="judge_incomplete",
                            model_kind="judge",
                        )
                        facts_by_key[fk] = FailureFact(
                            fact_key=fk,
                            fact_id=fk.stable_fact_id(),
                            status="incomplete",
                            classification="gap",
                            summary=j_reason or "Corrupted or incomplete judge verdict",
                            gap_reason=j_reason or "invalid_judge_response",
                            owner="group-E",
                            data_recovery_plan="Re-run judge with pinned rubric and verify complete criteria.",
                        )
                        doc_gaps.append(f"{metric}: {j_reason or 'invalid_judge_response'}")
                        _add_gap(
                            ukey,
                            kind="incomplete_verdict",
                            reason=f"{metric}: {j_reason or 'invalid_judge_response'}",
                        )
                    elif j_st == "fail":
                        mo_ev_tuple = _build_record_evidence_tuple(
                            unit_event_by_id=unit_event_by_id,
                            rec_session_id=rec_session_id,
                            rec_trace_id=rec_trace_id,
                            rec_bundle_ref=rec_bundle_ref,
                            rec_bundle_sha256=rec_bundle_sha256,
                            event_id_val=mo.get("event_id") or embedded_verdict.get("event_id"),
                            seq_val=mo.get("seq"),
                            trace_id_val=mo.get("trace_id"),
                            span_id_val=mo.get("span_id"),
                            tact_val=mo_tact,
                            bundle_ref_val=mo.get("bundle_ref"),
                            bundle_sha_val=mo.get("bundle_sha256"),
                        )
                        for crit in failed_crits:
                            cnum = int(crit["number"])
                            fk = FailureFactKey(
                                unit_key=ukey,
                                metric=metric,
                                slice_kind="primary_judge",
                                tact=mo_tact,
                                criterion_number=cnum,
                                scope_kind="session" if rec_session_id else None,
                                scope_id=rec_session_id,
                                check_flag="judge_criterion",
                                model_kind="judge",
                            )
                            facts_by_key[fk] = FailureFact(
                                fact_key=fk,
                                fact_id=fk.stable_fact_id(),
                                status="fail",
                                classification="fact",
                                summary=str(crit.get("basis") or f"Criterion {cnum} failed"),
                                criterion_ref=f"{embedded_verdict.get('rubric') or metric}#criterion-{cnum}",
                                judge_basis=str(crit.get("basis") or ""),
                                manual_verification_status=str(
                                    embedded_verdict.get("manual_review_status") or "pending_human_review"
                                ),
                                evidence=mo_ev_tuple,
                            )
                    continue

                if mo_status in ("fail", "incomplete") and metric != "e2e":
                    sk_kind = (
                        "e2e_state"
                        if metric == "e2e-expected-state"
                        else ("primary_judge" if metric.startswith("judge-") else "primary_rb")
                    )
                    fk = FailureFactKey(
                        unit_key=ukey,
                        metric=metric,
                        slice_kind=sk_kind,
                        tact=mo_tact,
                        criterion_number=None,
                        scope_kind="session" if rec_session_id else None,
                        scope_id=rec_session_id,
                        check_flag=str(
                            mo.get("check_flag")
                            or ("incomplete_check" if mo_status == "incomplete" else "metric_fail")
                        ),
                        model_kind="candidate",
                    )
                    ev_refs_tuple = _build_record_evidence_tuple(
                        unit_event_by_id=unit_event_by_id,
                        rec_session_id=rec_session_id,
                        rec_trace_id=rec_trace_id,
                        rec_bundle_ref=rec_bundle_ref,
                        rec_bundle_sha256=rec_bundle_sha256,
                        event_id_val=mo.get("event_id"),
                        seq_val=mo.get("seq"),
                        trace_id_val=mo.get("trace_id"),
                        span_id_val=mo.get("span_id"),
                        tact_val=mo_tact,
                        field_path_val=mo.get("field_path"),
                        expected_val=mo.get("expected_value"),
                        actual_val=mo.get("actual_value"),
                        unit_val=mo.get("unit"),
                        bundle_ref_val=mo.get("bundle_ref"),
                        bundle_sha_val=mo.get("bundle_sha256"),
                    )
                    facts_by_key[fk] = FailureFact(
                        fact_key=fk,
                        fact_id=fk.stable_fact_id(),
                        status="fail" if mo_status == "fail" else "incomplete",
                        classification="fact" if mo_status == "fail" else "gap",
                        summary=mo_reason or f"Metric {metric} reported {mo_status}",
                        expected_branch=str(mo["branch"]) if mo.get("branch") else rec_expected_branch,
                        expected_value=str(mo["expected_value"])
                        if mo.get("expected_value") is not None
                        else None,
                        actual_value=str(mo["actual_value"]) if mo.get("actual_value") is not None else None,
                        unit=str(mo["unit"]) if mo.get("unit") else None,
                        evidence=ev_refs_tuple,
                        gap_reason=mo_reason if mo_status == "incomplete" else None,
                    )
                    if mo_status == "incomplete":
                        doc_gaps.append(f"{metric}: {mo_reason or 'incomplete'}")
                        _add_gap(
                            ukey, kind="incomplete_check", reason=f"{metric}: {mo_reason or 'incomplete'}"
                        )

            # 4b. Top-level judge_results dict in raw record
            rec_judge_results = _as_mapping(rec.get("judge_results"))
            for j_metric, j_val in sorted(rec_judge_results.items()):
                if not isinstance(j_val, Mapping):
                    continue
                j_tact = _parse_tact_number(j_val.get("turn") or j_val.get("tact")) or rec_tact
                j_st, j_reason, failed_crits, is_corrupt = _inspect_judge_verdict_payload(
                    str(j_metric), j_val
                )
                primary_statuses.append(j_st)
                if j_st == "fail":
                    text_eval_status = "fail"
                elif j_st == "incomplete" and text_eval_status != "fail":
                    text_eval_status = "incomplete"
                elif j_st == "pass" and text_eval_status is None:
                    text_eval_status = "pass"

                if is_corrupt or j_st == "incomplete":
                    fk = FailureFactKey(
                        unit_key=ukey,
                        metric=str(j_metric),
                        slice_kind="primary_judge",
                        tact=j_tact,
                        criterion_number=None,
                        scope_kind="session" if rec_session_id else None,
                        scope_id=rec_session_id,
                        check_flag="judge_incomplete",
                        model_kind="judge",
                    )
                    facts_by_key[fk] = FailureFact(
                        fact_key=fk,
                        fact_id=fk.stable_fact_id(),
                        status="incomplete",
                        classification="gap",
                        summary=j_reason or "Corrupted or incomplete judge verdict",
                        gap_reason=j_reason or "invalid_judge_response",
                        owner="group-E",
                        data_recovery_plan="Re-run judge with pinned rubric and verify complete criteria.",
                    )
                    doc_gaps.append(f"{j_metric}: {j_reason or 'invalid_judge_response'}")
                    _add_gap(
                        ukey,
                        kind="incomplete_verdict",
                        reason=f"{j_metric}: {j_reason or 'invalid_judge_response'}",
                    )
                elif j_st == "fail":
                    j_ev_tuple = _build_record_evidence_tuple(
                        unit_event_by_id=unit_event_by_id,
                        rec_session_id=rec_session_id,
                        rec_trace_id=rec_trace_id,
                        rec_bundle_ref=rec_bundle_ref,
                        rec_bundle_sha256=rec_bundle_sha256,
                        event_id_val=j_val.get("event_id"),
                        tact_val=j_tact,
                    )
                    if failed_crits:
                        for crit in failed_crits:
                            cnum = int(crit["number"])
                            fk = FailureFactKey(
                                unit_key=ukey,
                                metric=str(j_metric),
                                slice_kind="primary_judge",
                                tact=j_tact,
                                criterion_number=cnum,
                                scope_kind="session" if rec_session_id else None,
                                scope_id=rec_session_id,
                                check_flag="judge_criterion",
                                model_kind="judge",
                            )
                            prev_fact = facts_by_key.get(fk)
                            eff_ev = (
                                prev_fact.evidence
                                if (prev_fact is not None and prev_fact.evidence)
                                else j_ev_tuple
                            )
                            facts_by_key[fk] = FailureFact(
                                fact_key=fk,
                                fact_id=fk.stable_fact_id(),
                                status="fail",
                                classification="fact",
                                summary=str(crit.get("basis") or f"Criterion {cnum} failed"),
                                criterion_ref=f"{j_val.get('rubric') or j_metric}#criterion-{cnum}",
                                judge_basis=str(crit.get("basis") or ""),
                                manual_verification_status=str(
                                    j_val.get("manual_review_status") or "pending_human_review"
                                ),
                                evidence=eff_ev,
                            )
                    else:
                        fk = FailureFactKey(
                            unit_key=ukey,
                            metric=str(j_metric),
                            slice_kind="primary_judge",
                            tact=j_tact,
                            criterion_number=None,
                            scope_kind="session" if rec_session_id else None,
                            scope_id=rec_session_id,
                            check_flag="judge_fail",
                            model_kind="judge",
                        )
                        prev_fact = facts_by_key.get(fk)
                        eff_ev = (
                            prev_fact.evidence
                            if (prev_fact is not None and prev_fact.evidence)
                            else j_ev_tuple
                        )
                        facts_by_key[fk] = FailureFact(
                            fact_key=fk,
                            fact_id=fk.stable_fact_id(),
                            status="fail",
                            classification="fact",
                            summary=j_reason or f"Judge verdict {j_metric} failed",
                            evidence=eff_ev,
                        )

            # 4c. State-write-before-consent check (O-07-T04)
            wov_hit, wov_ev, wov_msg = _detect_write_before_consent_evidence(
                unit_events,
                state_details=state_details_for_rec,
                default_scope_id=rec_session_id,
            )
            if wov_hit:
                state_status = "fail"
                primary_statuses.append("fail")
                fk = FailureFactKey(
                    unit_key=ukey,
                    metric="e2e-expected-state",
                    slice_kind="e2e_state",
                    tact=rec_tact,
                    criterion_number=None,
                    scope_kind="session" if rec_session_id else None,
                    scope_id=rec_session_id,
                    check_flag="write_before_consent",
                    model_kind="candidate",
                )
                facts_by_key[fk] = FailureFact(
                    fact_key=fk,
                    fact_id=fk.stable_fact_id(),
                    status="fail",
                    classification="fact",
                    summary=wov_msg or "State write executed before user consent",
                    expected_branch="consent_before_write",
                    expected_value="consent_seq < write_seq",
                    actual_value="write_before_consent",
                    evidence=wov_ev,
                )

            # 4d. Chain report reconciliation & break-before-reply guard (O-07-T05)
            orig_cr = rec.get("chain_report")
            if isinstance(orig_cr, Mapping):
                reconciled_cr = reconcile_chain_report_with_judge(rec)
                assert reconciled_cr is not None
                cr_status = str(reconciled_cr.get("status") or "incomplete")
                if cr_status in ("pass", "fail", "incomplete"):
                    primary_statuses.append(cr_status)
                if cr_status in ("fail", "incomplete"):
                    orig_div = orig_cr.get("first_divergence")
                    raw_div = reconciled_cr.get("first_divergence")
                    turns_seq = reconciled_cr.get("turns") or ()
                    div_tact: int | None = None
                    reply_absent = False
                    for idx_t, t_item in enumerate(turns_seq, start=1):
                        if not isinstance(t_item, Mapping):
                            continue
                        t_num = _parse_tact_number(t_item.get("turn") or t_item.get("tact")) or idx_t
                        t_st = str(t_item.get("status") or "")
                        if t_st in ("fail", "incomplete", "unexecuted") and div_tact is None:
                            div_tact = t_num
                        if (
                            t_item.get("reply_absent") is True
                            or t_item.get("status") == "unexecuted"
                            or (
                                t_st == "fail"
                                and t_item.get("assistant_reply") is None
                                and "assistant_reply" in t_item
                            )
                        ):
                            reply_absent = True
                    if reconciled_cr.get("reply_absent") is True or rec.get("reply_absent") is True:
                        reply_absent = True
                    if (
                        reply_absent
                        and isinstance(orig_div, str)
                        and orig_div
                        and (raw_div is None or ":pending_judge:" in str(raw_div))
                    ):
                        first_divergence = orig_div
                    elif raw_div is not None:
                        first_divergence = str(raw_div)
                    if div_tact is None:
                        div_tact = _parse_tact_number(first_divergence)
                    if first_divergence_tact is None:
                        first_divergence_tact = div_tact
                    if reply_absent:
                        # Explicitly NEVER invoke judge_invoker for absent reply text!
                        judge_invoked_for_absent_reply = False
                        if text_eval_status is None:
                            text_eval_status = "skipped_absent_reply"
                    elif judge_invoker is not None and not rec_judge_results:
                        # Only valid to invoke judge if reply text is genuinely present AND pending.
                        pending = rec.get("pending_judge_tasks") or ()
                        for task in pending:
                            if isinstance(task, Mapping) and task.get("candidate"):
                                judge_invoker(task)

                    fk = FailureFactKey(
                        unit_key=ukey,
                        metric="chain",
                        slice_kind="chain",
                        tact=div_tact,
                        criterion_number=None,
                        scope_kind="session" if rec_session_id else None,
                        scope_id=rec_session_id,
                        check_flag="chain_divergence",
                        model_kind="candidate",
                    )
                    facts_by_key[fk] = FailureFact(
                        fact_key=fk,
                        fact_id=fk.stable_fact_id(),
                        status="fail" if cr_status == "fail" else "incomplete",
                        classification="fact" if cr_status == "fail" else "gap",
                        summary=(
                            f"Chain diverged at tact {div_tact}: {first_divergence}"
                            if div_tact is not None
                            else f"Chain {cr_status}: {first_divergence or 'unspecified'}"
                        ),
                        first_divergence=first_divergence,
                        divergence_tact=div_tact,
                        evidence=_build_record_evidence_tuple(
                            unit_event_by_id=unit_event_by_id,
                            rec_session_id=rec_session_id,
                            rec_trace_id=rec_trace_id,
                            rec_bundle_ref=rec_bundle_ref,
                            rec_bundle_sha256=rec_bundle_sha256,
                            tact_val=div_tact,
                        ),
                        gap_reason=None if cr_status == "fail" else (first_divergence or "chain_incomplete"),
                    )

            # 4e. System outcome
            so = rec.get("system_outcome")
            if isinstance(so, Mapping):
                so_status = str(so.get("status") or "incomplete")
                if so_status in ("pass", "fail", "incomplete"):
                    primary_statuses.append(so_status)
                if so_status in ("fail", "incomplete"):
                    fk = FailureFactKey(
                        unit_key=ukey,
                        metric="system",
                        slice_kind="system",
                        tact=rec_tact,
                        criterion_number=None,
                        scope_kind="session" if rec_session_id else None,
                        scope_id=rec_session_id,
                        check_flag="system_fail" if so_status == "fail" else "system_incomplete",
                        model_kind="system",
                    )
                    facts_by_key[fk] = FailureFact(
                        fact_key=fk,
                        fact_id=fk.stable_fact_id(),
                        status="fail" if so_status == "fail" else "incomplete",
                        classification="fact" if so_status == "fail" else "gap",
                        summary=str(so.get("reason") or f"System test {so_status} (blocks release)"),
                        gap_reason=str(so.get("reason")) if so_status == "incomplete" else None,
                    )

        # Reconcile composite e2e status via mandatory rule: fail dominates incomplete!
        if state_status is not None or text_eval_status in ("pass", "fail", "incomplete"):
            comp_parts: list[str] = []
            if state_status in ("pass", "fail", "incomplete"):
                comp_parts.append(state_status)
            if text_eval_status in ("pass", "fail", "incomplete"):
                comp_parts.append(text_eval_status)
            if comp_parts:
                composite_e2e_status = _aggregate_statuses(comp_parts)
                primary_statuses.append(composite_e2e_status)

        # Check reconciled ingested.metric_checks for any conflict-induced incomplete checks
        for chk in checks_by_tvr.get((ukey.test_id, ukey.variant, ukey.repeat), ()):
            if chk.status == "incomplete" and chk.reason and "conflicting_outcomes" in chk.reason:
                primary_statuses.append("incomplete")
                fk = FailureFactKey(
                    unit_key=ukey,
                    metric=chk.metric,
                    slice_kind="conflict",
                    tact=chk.turn,
                    criterion_number=None,
                    scope_kind="session" if chk.session_id else None,
                    scope_id=chk.session_id,
                    check_flag="conflicting_outcomes",
                    model_kind="unknown",
                )
                facts_by_key[fk] = FailureFact(
                    fact_key=fk,
                    fact_id=fk.stable_fact_id(),
                    status="incomplete",
                    classification="gap",
                    summary=chk.reason,
                    gap_reason=chk.reason,
                )
                doc_gaps.append(chk.reason)

        overall_task_outcome: OutcomeKind = (
            _aggregate_statuses(primary_statuses) if primary_statuses else "pass"
        )

        # 4f. Attach format failures for this unit (EVEN IF overall_task_outcome == "pass"!)
        for fd in format_failures_by_unit.get(ukey, ()):
            sk_kind_f = str(fd["scope_kind"])
            sk_id_f = str(fd["scope_id"])
            mc_id_f = str(fd["model_call_id"])
            m_kind_f = "scripted" if fd.get("is_fixture") else "candidate"
            fd_reason = str(fd.get("reason") or "format_validation_error")
            matched_ev = event_by_model_call.get((sk_kind_f, sk_id_f, mc_id_f))
            ev_id_f = str(matched_ev["event_id"]) if (matched_ev and matched_ev.get("event_id")) else None
            ev_seq_f = int(matched_ev["seq"]) if (matched_ev and _is_pos_int(matched_ev.get("seq"))) else None
            ev_tid_f = str(matched_ev["trace_id"]) if (matched_ev and matched_ev.get("trace_id")) else None
            ev_sid_f = str(matched_ev["span_id"]) if (matched_ev and matched_ev.get("span_id")) else None

            if fd.get("fmt_json") == 0 or (fd.get("fmt_json") is None and fd.get("status") == "incomplete"):
                f_st: Literal["fail", "incomplete"] = "fail" if fd.get("fmt_json") == 0 else "incomplete"
                fk = FailureFactKey(
                    unit_key=ukey,
                    metric="fmt-json",
                    slice_kind="format",
                    tact=None,
                    criterion_number=None,
                    scope_kind=sk_kind_f,
                    scope_id=sk_id_f,
                    model_call_id=mc_id_f,
                    check_flag="fmt-json",
                    model_kind=m_kind_f,
                )
                facts_by_key[fk] = FailureFact(
                    fact_key=fk,
                    fact_id=fk.stable_fact_id(),
                    status=f_st,
                    classification="fact" if f_st == "fail" else "gap",
                    summary=f"Format turn {mc_id_f} failed fmt-json ({fd_reason}); task outcome={overall_task_outcome}",
                    expected_value="valid_single_tool_call_json",
                    actual_value=fd_reason,
                    task_overall_outcome=overall_task_outcome,
                    gap_reason=fd_reason if f_st == "incomplete" else None,
                    evidence=(
                        FailureEvidenceRef(
                            event_id=ev_id_f,
                            scope_kind=sk_kind_f,
                            scope_id=sk_id_f,
                            seq=ev_seq_f,
                            trace_id=ev_tid_f,
                            span_id=ev_sid_f,
                            role=str(fd["role"]) if fd.get("role") else None,
                            field_path="/payload/output",
                            expected_value="fmt_json=1",
                            actual_value=f"fmt_json={fd.get('fmt_json')}",
                            bundle_ref=rec_bundle_ref,
                            bundle_sha256=rec_bundle_sha256,
                        ),
                    ),
                )

            if fd.get("fmt_schema") == 0 or (
                fd.get("fmt_schema") is None and fd.get("status") == "incomplete"
            ):
                f_st2: Literal["fail", "incomplete"] = "fail" if fd.get("fmt_schema") == 0 else "incomplete"
                fk2 = FailureFactKey(
                    unit_key=ukey,
                    metric="fmt-schema",
                    slice_kind="format",
                    tact=None,
                    criterion_number=None,
                    scope_kind=sk_kind_f,
                    scope_id=sk_id_f,
                    model_call_id=mc_id_f,
                    check_flag="fmt-schema",
                    model_kind=m_kind_f,
                )
                facts_by_key[fk2] = FailureFact(
                    fact_key=fk2,
                    fact_id=fk2.stable_fact_id(),
                    status=f_st2,
                    classification="fact" if f_st2 == "fail" else "gap",
                    summary=f"Format turn {mc_id_f} failed fmt-schema ({fd_reason}); task outcome={overall_task_outcome}",
                    expected_value="valid_tool_arguments_schema",
                    actual_value=fd_reason,
                    task_overall_outcome=overall_task_outcome,
                    gap_reason=fd_reason if f_st2 == "incomplete" else None,
                    evidence=(
                        FailureEvidenceRef(
                            event_id=ev_id_f,
                            scope_kind=sk_kind_f,
                            scope_id=sk_id_f,
                            seq=ev_seq_f,
                            trace_id=ev_tid_f,
                            span_id=ev_sid_f,
                            role=str(fd["role"]) if fd.get("role") else None,
                            field_path="/payload/output",
                            expected_value="fmt_schema=1",
                            actual_value=f"fmt_schema={fd.get('fmt_schema')}",
                            bundle_ref=rec_bundle_ref,
                            bundle_sha256=rec_bundle_sha256,
                        ),
                    ),
                )

        if not facts_by_key:
            continue

        sorted_facts = tuple(
            facts_by_key[k] for k in sorted(facts_by_key.keys(), key=lambda fk: fk.canonical_key())
        )
        all_facts.extend(sorted_facts)

        doc_status: FailureDocStatus
        if overall_task_outcome == "pass":
            doc_status = "pass_with_format_error"
        elif overall_task_outcome == "fail":
            doc_status = "fail"
        else:
            doc_status = "incomplete"

        bucket: FailureBucket
        if ukey.split == "closed_holdout":
            bucket = "closed_holdout"
        elif ukey.split == "system":
            bucket = "system"
        elif ukey.split == "extra":
            bucket = "extra"
        else:
            bucket = "main"

        documents.append(
            FailureCaseDocument(
                case_id=ukey.stable_case_id(),
                unit_key=ukey,
                bucket=bucket,
                status=doc_status,
                overall_task_outcome=overall_task_outcome,
                state_status=state_status,
                text_eval_status=text_eval_status,
                composite_e2e_status=composite_e2e_status,
                first_divergence=first_divergence,
                first_divergence_tact=first_divergence_tact,
                judge_invoked_for_absent_reply=judge_invoked_for_absent_reply,
                build_version=rec_build_version,
                expected_branch=rec_expected_branch,
                user_impact=rec_user_impact,
                proven_mechanism="; ".join(sorted(set(doc_proven_mechanisms)))
                if doc_proven_mechanisms
                else None,
                open_hypotheses=tuple(sorted(set(doc_hypotheses))),
                gaps=tuple(sorted(set(doc_gaps))),
                facts=sorted_facts,
                owner=rec_owner,
                proposed_fix=rec_proposed_fix,
                regression_test=rec_regression_test,
                replay_status=rec_replay_status,
                node_isolate_comparison=rec_node_cmp,
            )
        )

    documents.sort(key=lambda d: d.unit_key.canonical_key())
    all_facts.sort(key=lambda f: f.fact_key.canonical_key())
    open_gaps.sort(key=lambda g: (g.kind, g.gap_id))

    # Step 5: Double Counter verification (documents AND nested facts)
    doc_check = verify_multiplicity_one(
        [d.unit_key.canonical_key() for d in documents],
        label="failure_documents",
    )
    fact_check = verify_multiplicity_one(
        [f.fact_key.canonical_key() for f in all_facts],
        label="failure_facts",
    )
    mult_errors: list[str] = []
    if not doc_check.ok:
        mult_errors.append(f"Duplicate document keys: {doc_check.duplicate_counts}")
    if not fact_check.ok:
        mult_errors.append(f"Duplicate nested fact keys: {fact_check.duplicate_counts}")

    return FailureInventory(
        cycle_id=cycle_id,
        dataset=dataset,
        documents=tuple(documents),
        facts=tuple(all_facts),
        open_gaps=tuple(open_gaps),
        duplicate_deliveries_collapsed=duplicate_deliveries + ingested.duplicate_observations_collapsed,
        doc_multiplicity_ok=doc_check.ok,
        fact_multiplicity_ok=fact_check.ok,
        multiplicity_errors=tuple(mult_errors),
    )


# ---------------------------------------------------------------------------
# 3. Exact Pointer, Two-Stage JSON-in-String & Slice Verification (07.2, T02/T06/T08)
# ---------------------------------------------------------------------------

TwoStagePointerReason = Literal[
    "ok",
    "missing",
    "invalid_pointer",
    "end_of_list_rejected",
    "outer_not_string",
    "invalid_embedded_json",
]

EvidenceClaimReason = Literal[
    "ok",
    "missing",
    "invalid_pointer",
    "end_of_list_rejected",
    "outer_not_string",
    "invalid_embedded_json",
    "value_mismatch",
    "type_mismatch",
    "unit_mismatch",
    "target_not_string",
    "invalid_slice_bounds",
    "excerpt_mismatch",
    "slice_crosses_line_boundary",
    "line_prefix_mismatch",
]


@dataclass(frozen=True)
class TwoStagePointerResult:
    """Result of resolving a direct or JSON-inside-string two-stage RFC 6901 pointer."""

    outer_pointer: str
    inner_pointer: str | None
    found: bool
    value: Any
    reason: TwoStagePointerReason


@dataclass(frozen=True)
class EvidenceClaimVerification:
    """Verification outcome for one pointer, value/unit, codepoint slice, and line-prefix anchor."""

    ok: bool
    reason: EvidenceClaimReason
    outer_pointer: str
    inner_pointer: str | None
    actual_value: Any
    expected_value: Any
    actual_slice: str | None = None
    expected_excerpt: str | None = None
    line_text: str | None = None
    required_line_prefix: str | None = None


def dot_path_to_json_pointer(path: str) -> str:
    """Convert dot/bracket field paths (e.g. ``payload.result.data[0].mount``) to RFC 6901 pointer."""
    if path == "" or path.startswith("/"):
        return path
    tokens: list[str] = []
    for match in _DOT_BRACKET_RE.finditer(path):
        seg = match.group(1) if match.group(1) is not None else match.group(2)
        escaped = seg.replace("~", "~0").replace("/", "~1")
        tokens.append(escaped)
    return "/" + "/".join(tokens) if tokens else ""


def parse_two_stage_path(path: str) -> tuple[str, str | None]:
    """Parse ``outer → inner`` or ``outer -> inner`` paths into RFC 6901 ``(outer, inner)``."""
    if "→" in path:
        outer_raw, inner_raw = path.split("→", 1)
        return dot_path_to_json_pointer(outer_raw.strip()), dot_path_to_json_pointer(inner_raw.strip())
    if "->" in path:
        outer_raw, inner_raw = path.split("->", 1)
        return dot_path_to_json_pointer(outer_raw.strip()), dot_path_to_json_pointer(inner_raw.strip())
    return dot_path_to_json_pointer(path.strip()), None


def resolve_two_stage_pointer(
    document: Any,
    outer_pointer: str,
    inner_pointer: str | None = None,
) -> TwoStagePointerResult:
    """Resolve an RFC 6901 outer pointer and optional inner pointer inside an embedded JSON string."""
    outer_ptr = (
        dot_path_to_json_pointer(outer_pointer)
        if outer_pointer and not outer_pointer.startswith("/")
        else outer_pointer
    )
    stage1 = resolve_evidence_pointer(document, outer_ptr)
    if not stage1.found:
        return TwoStagePointerResult(
            outer_pointer=outer_ptr,
            inner_pointer=inner_pointer,
            found=False,
            value=MISSING,
            reason=stage1.reason,
        )

    if inner_pointer is None:
        return TwoStagePointerResult(
            outer_pointer=outer_ptr,
            inner_pointer=None,
            found=True,
            value=stage1.value,
            reason="ok",
        )

    inner_ptr = (
        dot_path_to_json_pointer(inner_pointer)
        if inner_pointer and not inner_pointer.startswith("/")
        else inner_pointer
    )
    if not isinstance(stage1.value, str):
        return TwoStagePointerResult(
            outer_pointer=outer_ptr,
            inner_pointer=inner_ptr,
            found=False,
            value=MISSING,
            reason="outer_not_string",
        )
    try:
        embedded = json.loads(stage1.value)
    except json.JSONDecodeError:
        return TwoStagePointerResult(
            outer_pointer=outer_ptr,
            inner_pointer=inner_ptr,
            found=False,
            value=MISSING,
            reason="invalid_embedded_json",
        )

    stage2 = resolve_evidence_pointer(embedded, inner_ptr)
    if not stage2.found:
        return TwoStagePointerResult(
            outer_pointer=outer_ptr,
            inner_pointer=inner_ptr,
            found=False,
            value=MISSING,
            reason=stage2.reason,
        )
    return TwoStagePointerResult(
        outer_pointer=outer_ptr,
        inner_pointer=inner_ptr,
        found=True,
        value=stage2.value,
        reason="ok",
    )


def verify_evidence_claim(
    document: Any,
    outer_pointer: str,
    *,
    inner_pointer: str | None = None,
    expected_value: Any = MISSING,
    expected_unit: str | None = None,
    actual_unit: str | None = None,
    slice_start: int | None = None,
    slice_end: int | None = None,
    expected_excerpt: str | None = None,
    required_line_prefix: str | None = None,
    anchor_same_line: bool = True,
) -> EvidenceClaimVerification:
    """Strictly verify a direct/two-stage JSON pointer claim, value/unit, codepoint slice & line prefix."""
    res = resolve_two_stage_pointer(document, outer_pointer, inner_pointer)
    if not res.found:
        return EvidenceClaimVerification(
            ok=False,
            reason=res.reason,
            outer_pointer=res.outer_pointer,
            inner_pointer=res.inner_pointer,
            actual_value=MISSING,
            expected_value=expected_value,
        )

    if expected_unit is not None and actual_unit != expected_unit:
        return EvidenceClaimVerification(
            ok=False,
            reason="unit_mismatch",
            outer_pointer=res.outer_pointer,
            inner_pointer=res.inner_pointer,
            actual_value=res.value,
            expected_value=expected_value,
        )

    if expected_value is not MISSING and not strict_json_equal(res.value, expected_value):
        reason: EvidenceClaimReason = (
            "type_mismatch" if type(res.value) is not type(expected_value) else "value_mismatch"
        )
        return EvidenceClaimVerification(
            ok=False,
            reason=reason,
            outer_pointer=res.outer_pointer,
            inner_pointer=res.inner_pointer,
            actual_value=res.value,
            expected_value=expected_value,
        )

    check_slice = slice_start is not None or slice_end is not None or expected_excerpt is not None
    if check_slice:
        if not isinstance(res.value, str):
            return EvidenceClaimVerification(
                ok=False,
                reason="target_not_string",
                outer_pointer=res.outer_pointer,
                inner_pointer=res.inner_pointer,
                actual_value=res.value,
                expected_value=expected_value,
                expected_excerpt=expected_excerpt,
                required_line_prefix=required_line_prefix,
            )
        text = res.value
        if (
            not _is_strict_int(slice_start)
            or not _is_strict_int(slice_end)
            or slice_start is None
            or slice_end is None
            or slice_start < 0
            or slice_start >= slice_end
            or slice_end > len(text)
        ):
            return EvidenceClaimVerification(
                ok=False,
                reason="invalid_slice_bounds",
                outer_pointer=res.outer_pointer,
                inner_pointer=res.inner_pointer,
                actual_value=text,
                expected_value=expected_value,
                expected_excerpt=expected_excerpt,
                required_line_prefix=required_line_prefix,
            )

        actual_slice = text[slice_start:slice_end]
        line_start = text.rfind("\n", 0, slice_start) + 1
        next_nl = text.find("\n", slice_start)
        line_end = len(text) if next_nl == -1 else next_nl
        line_text = text[line_start:line_end]

        if expected_excerpt is not None and actual_slice != expected_excerpt:
            return EvidenceClaimVerification(
                ok=False,
                reason="excerpt_mismatch",
                outer_pointer=res.outer_pointer,
                inner_pointer=res.inner_pointer,
                actual_value=actual_slice,
                expected_value=expected_excerpt,
                actual_slice=actual_slice,
                expected_excerpt=expected_excerpt,
                line_text=line_text,
                required_line_prefix=required_line_prefix,
            )

        if anchor_same_line and slice_end > line_end:
            return EvidenceClaimVerification(
                ok=False,
                reason="slice_crosses_line_boundary",
                outer_pointer=res.outer_pointer,
                inner_pointer=res.inner_pointer,
                actual_value=actual_slice,
                expected_value=expected_excerpt,
                actual_slice=actual_slice,
                expected_excerpt=expected_excerpt,
                line_text=line_text,
                required_line_prefix=required_line_prefix,
            )

        if required_line_prefix is not None and not line_text.startswith(required_line_prefix):
            return EvidenceClaimVerification(
                ok=False,
                reason="line_prefix_mismatch",
                outer_pointer=res.outer_pointer,
                inner_pointer=res.inner_pointer,
                actual_value=actual_slice,
                expected_value=expected_excerpt,
                actual_slice=actual_slice,
                expected_excerpt=expected_excerpt,
                line_text=line_text,
                required_line_prefix=required_line_prefix,
            )

        return EvidenceClaimVerification(
            ok=True,
            reason="ok",
            outer_pointer=res.outer_pointer,
            inner_pointer=res.inner_pointer,
            actual_value=actual_slice,
            expected_value=expected_excerpt if expected_excerpt is not None else expected_value,
            actual_slice=actual_slice,
            expected_excerpt=expected_excerpt,
            line_text=line_text,
            required_line_prefix=required_line_prefix,
        )

    return EvidenceClaimVerification(
        ok=True,
        reason="ok",
        outer_pointer=res.outer_pointer,
        inner_pointer=res.inner_pointer,
        actual_value=res.value,
        expected_value=expected_value,
    )


@dataclass(frozen=True)
class Mr1eVerificationReport:
    """Verification report for ``docs/plans/O/MR-1e.trace.json`` against real E-F05 artifacts."""

    ok: bool
    source_hashes_ok: bool
    manifest_ok: bool
    events_verified: tuple[int, ...]
    root_total_bytes_seq10: int | None
    root_total_bytes_seq11_input: int | None
    root_total_bytes_seq11_sent: int | None
    exact_gib: float | None
    expected_rounded_gib: float | None
    reported_gib_text: str | None
    divergence_stage: str | None
    state_status: str | None
    judge_status: str | None
    unmet_criteria_numbers: tuple[int, ...]
    other_judge_claims_open: bool
    excluded_from_new_run_denominators: Literal[True] = True
    errors: tuple[str, ...] = ()


def verify_mr1e_trace_bundle(
    trace_json_path: Path | str,
    repo_root: Path | str,
    *,
    trace_override: Mapping[str, Any] | None = None,
    root_volume_line_prefix: str = "• / (",
) -> Mr1eVerificationReport:
    """Verify ``MR-1e.trace.json`` against real ``runs/e-f05-live-replay/`` artifacts (``O-07-T02``/``T08``)."""
    root = Path(repo_root)
    trace_data: Mapping[str, Any] = (
        trace_override
        if trace_override is not None
        else json.loads(Path(trace_json_path).read_text(encoding="utf-8"))
    )

    errors: list[str] = []
    source_hashes_ok = True
    source_paths: dict[str, Path] = {}
    for src in trace_data.get("sources") or ():
        rel_path = str(src["path"])
        expected_sha = str(src["sha256"])
        full_path = root / rel_path
        source_paths[rel_path] = full_path
        if not full_path.is_file():
            source_hashes_ok = False
            errors.append(f"Missing source file: {rel_path}")
            continue
        actual_sha = _sha256_file(full_path)
        if actual_sha != expected_sha:
            source_hashes_ok = False
            errors.append(f"SHA-256 mismatch for {rel_path}: {actual_sha} != {expected_sha}")

    bundle_path = root / "runs/e-f05-live-replay/observations-bundle.json"
    report_path = root / "runs/e-f05-live-replay/replay-report.json"
    if not bundle_path.is_file() or not report_path.is_file():
        return Mr1eVerificationReport(
            ok=False,
            source_hashes_ok=False,
            manifest_ok=False,
            events_verified=(),
            root_total_bytes_seq10=None,
            root_total_bytes_seq11_input=None,
            root_total_bytes_seq11_sent=None,
            exact_gib=None,
            expected_rounded_gib=None,
            reported_gib_text=None,
            divergence_stage=None,
            state_status=None,
            judge_status=None,
            unmet_criteria_numbers=(),
            other_judge_claims_open=True,
            errors=tuple(errors or ["Missing MR-1e bundle or replay-report files."]),
        )

    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    report = json.loads(report_path.read_text(encoding="utf-8"))

    # Manifest parity
    manifest_ok = True
    trace_manifest = trace_data.get("manifest") or {}
    bundle_manifest = bundle.get("manifest") or {}
    for m_key in ("run_id", "test_id", "test_hash", "variant", "repeat", "seed", "tact", "scenario_code"):
        if not strict_json_equal(trace_manifest.get(m_key), bundle_manifest.get(m_key)):
            manifest_ok = False
            errors.append(
                f"Manifest mismatch for {m_key}: trace={trace_manifest.get(m_key)!r} "
                f"!= bundle={bundle_manifest.get(m_key)!r}"
            )
    b_dhash = (bundle_manifest.get("build") or {}).get("dataset_hash")
    if trace_data.get("dataset_hash") != b_dhash:
        manifest_ok = False
        errors.append(f"dataset_hash mismatch: {trace_data.get('dataset_hash')!r} != {b_dhash!r}")
    if trace_data.get("session_id") != bundle.get("live_session_id"):
        manifest_ok = False
        errors.append("session_id mismatch against bundle.live_session_id")
    bundle_events = bundle.get("events") or []
    if trace_data.get("source_event_count") != len(bundle_events):
        manifest_ok = False
        errors.append(
            f"source_event_count mismatch: {trace_data.get('source_event_count')} != {len(bundle_events)}"
        )

    ev_by_seq: dict[int, Mapping[str, Any]] = {int(ev["seq"]): ev for ev in bundle_events}
    events_verified: list[int] = []
    root_total_seq10: int | None = None
    root_total_seq11_in: int | None = None
    root_total_seq11_sent: int | None = None
    reported_gib_text: str | None = None

    for t_ev in trace_data.get("events") or ():
        seq = int(t_ev["seq"])
        src_ev = ev_by_seq.get(seq)
        if src_ev is None:
            errors.append(f"Event seq={seq} missing from observations-bundle.json")
            continue

        ev_ok = True
        for meta_key in (
            "event_id",
            "kind",
            "role",
            "trace_id",
            "span_id",
            "run_id",
            "turn_id",
            "call_id",
            "parent_call_id",
            "model_call_id",
            "attempt_no",
        ):
            if meta_key in t_ev and not strict_json_equal(src_ev.get(meta_key), t_ev[meta_key]):
                ev_ok = False
                errors.append(
                    f"seq={seq} metadata {meta_key} mismatch: {src_ev.get(meta_key)!r} != {t_ev[meta_key]!r}"
                )

        # Verify all direct and two-stage fields
        for raw_path, expected_val in (t_ev.get("fields") or {}).items():
            outer_p, inner_p = parse_two_stage_path(str(raw_path))
            chk = verify_evidence_claim(
                src_ev,
                outer_p,
                inner_pointer=inner_p,
                expected_value=expected_val,
            )
            if not chk.ok:
                ev_ok = False
                errors.append(
                    f"seq={seq} field {raw_path!r} failed ({chk.reason}): "
                    f"actual={chk.actual_value!r}, expected={expected_val!r}"
                )
            elif seq == 10 and raw_path == "payload.result.data[0].total_bytes":
                root_total_seq10 = int(chk.actual_value)
            elif seq == 11 and "input" in raw_path and "total_bytes" in raw_path:
                root_total_seq11_in = int(chk.actual_value)
            elif seq == 11 and "sent_http_json" in raw_path and "total_bytes" in raw_path:
                root_total_seq11_sent = int(chk.actual_value)

        # Verify exact codepoint slice excerpt + root-volume line-prefix anchoring for seqs 18, 20, 21
        excerpt_cfg = t_ev.get("excerpt")
        if isinstance(excerpt_cfg, Mapping):
            outer_p, inner_p = parse_two_stage_path(str(excerpt_cfg["path"]))
            req_prefix = root_volume_line_prefix if seq in (18, 20, 21) else None
            ex_chk = verify_evidence_claim(
                src_ev,
                outer_p,
                inner_pointer=inner_p,
                slice_start=excerpt_cfg.get("start"),
                slice_end=excerpt_cfg.get("end"),
                expected_excerpt=str(excerpt_cfg.get("text")),
                required_line_prefix=req_prefix,
            )
            if not ex_chk.ok:
                ev_ok = False
                errors.append(
                    f"seq={seq} excerpt {excerpt_cfg.get('path')!r} "
                    f"[{excerpt_cfg.get('start')}, {excerpt_cfg.get('end')}) failed ({ex_chk.reason}): "
                    f"line={ex_chk.line_text!r}"
                )
            elif seq == 12 and ex_chk.actual_slice is not None:
                reported_gib_text = ex_chk.actual_slice

        if ev_ok:
            events_verified.append(seq)

    # Verify evaluation parity against replay-report.json
    e2e_out = report.get("e2e_live_outcome") or {}
    state_status = (e2e_out.get("state_check") or {}).get("status")
    judge_verdict = e2e_out.get("judge_verdict") or {}
    judge_status = judge_verdict.get("status")
    loc = e2e_out.get("localization") or {}
    divergence_stage = loc.get("divergence_stage")

    trace_eval = trace_data.get("evaluation") or {}
    for ev_path, expected_eval_val in trace_eval.items():
        outer_p, inner_p = parse_two_stage_path(str(ev_path))
        eval_chk = verify_evidence_claim(
            e2e_out,
            outer_p,
            inner_pointer=inner_p,
            expected_value=expected_eval_val,
        )
        if not eval_chk.ok:
            errors.append(
                f"evaluation.{ev_path} failed ({eval_chk.reason}): "
                f"actual={eval_chk.actual_value!r}, expected={expected_eval_val!r}"
            )

    if divergence_stage != "none":
        errors.append(f"Expected preserved divergence_stage='none', got {divergence_stage!r}")

    criteria_list = _as_seq(judge_verdict.get("criteria"))
    unmet_nums = tuple(
        int(c["number"])
        for c in criteria_list
        if isinstance(c, Mapping) and c.get("met") is False and _is_pos_int(c.get("number"))
    )
    other_claims_open = any(n != 2 for n in unmet_nums) or (
        2 in unmet_nums
        and any(
            isinstance(c, Mapping)
            and c.get("number") == 2
            and ("26,5" in str(c.get("basis") or "") or "10.0.1.12" in str(c.get("basis") or ""))
            for c in criteria_list
        )
    )

    exact_gib: float | None = None
    expected_rounded_gib: float | None = None
    if root_total_seq10 is not None:
        exact_gib = root_total_seq10 / _GIB_DIVISOR
        expected_rounded_gib = round(exact_gib, 1)

    return Mr1eVerificationReport(
        ok=len(errors) == 0 and source_hashes_ok and manifest_ok,
        source_hashes_ok=source_hashes_ok,
        manifest_ok=manifest_ok,
        events_verified=tuple(sorted(events_verified)),
        root_total_bytes_seq10=root_total_seq10,
        root_total_bytes_seq11_input=root_total_seq11_in,
        root_total_bytes_seq11_sent=root_total_seq11_sent,
        exact_gib=exact_gib,
        expected_rounded_gib=expected_rounded_gib,
        reported_gib_text=reported_gib_text,
        divergence_stage=str(divergence_stage) if divergence_stage is not None else None,
        state_status=str(state_status) if state_status is not None else None,
        judge_status=str(judge_status) if judge_status is not None else None,
        unmet_criteria_numbers=unmet_nums,
        other_judge_claims_open=other_claims_open,
        excluded_from_new_run_denominators=True,
        errors=tuple(errors),
    )


@dataclass(frozen=True)
class ToolAttributionReport:
    """Exact attribution for pre-launch SSH failures or multi-run same-handle reads (``O-07-T06``)."""

    ok: bool
    attribution_kind: Literal["pre_launch_ssh_failure", "handle_read", "ambiguous", "not_found"]
    session_id: str
    divergence_stage: str | None
    parent_call_id: str | None
    run_id: str | None
    call_id: str | None
    tool_name: str | None
    tool_event_id: str | None
    tool_seq: int | None
    child_agent_started_count: int
    downstream_model_call_id: str | None
    downstream_model_event_id: str | None
    downstream_model_seq: int | None
    replay_isolated_from_node_metrics: bool
    candidate_matches: tuple[tuple[str | None, str | None], ...] = ()
    error: str | None = None


def attribute_tool_or_delegate_failure(
    source: Any,
    *,
    session_id: str,
    parent_call_id: str | None = None,
    run_id: str | None = None,
    call_id: str | None = None,
    handle_name: str | None = None,
    is_replay: bool = False,
) -> ToolAttributionReport:
    """Attribute pre-launch SSH failure (``parent_call_id``, ``run_id=None``) or exact multi-run handle read.

    Never silently selects the last handle read when multiple runs/calls match without explicit
    ``(run_id, call_id)``.
    """
    app_replay_mod = _load_app_replay()
    eval_replay_mod = _load_eval_replay()
    obs_bundle_cls = app_replay_mod.ObservationsBundle
    load_observations_bundle = app_replay_mod.load_observations_bundle
    localize_first_divergence = eval_replay_mod.localize_first_divergence

    bundle_obj: Any = None
    if isinstance(source, obs_bundle_cls):
        bundle_obj = source
        raw_events = [_event_to_mapping(ev) for ev in source.events_for_scope("session", session_id)]
    elif isinstance(source, (str, Path)):
        bundle_obj = load_observations_bundle(source)
        raw_events = [_event_to_mapping(ev) for ev in bundle_obj.events_for_scope("session", session_id)]
    else:
        raw_events = [
            _event_to_mapping(ev)
            for ev in source
            if (_event_to_mapping(ev).get("scope_id") in (None, session_id))
        ]

    raw_events.sort(key=lambda e: (int(e.get("seq") or 0), str(e.get("event_id") or "")))

    # Case A: Pre-launch SSH failure attributed to parent delegate call with run_id=None.
    if parent_call_id is not None and run_id is None and call_id is None:
        pre_matches = [
            ev
            for ev in raw_events
            if ev.get("kind") == "tool.finished"
            and ev.get("call_id") == parent_call_id
            and ev.get("run_id") is None
            and isinstance(ev.get("payload"), Mapping)
            and ev["payload"].get("name") == "delegate"
            and ev["payload"].get("outcome") == "error"
        ]
        if not pre_matches:
            return ToolAttributionReport(
                ok=False,
                attribution_kind="not_found",
                session_id=session_id,
                divergence_stage=None,
                parent_call_id=parent_call_id,
                run_id=None,
                call_id=None,
                tool_name="delegate",
                tool_event_id=None,
                tool_seq=None,
                child_agent_started_count=0,
                downstream_model_call_id=None,
                downstream_model_event_id=None,
                downstream_model_seq=None,
                replay_isolated_from_node_metrics=is_replay,
                error=f"No pre-launch delegate error found for parent_call_id={parent_call_id!r} with run_id=None.",
            )
        ev = pre_matches[0]
        child_starts = sum(
            1
            for e in raw_events
            if e.get("kind") == "agent.started" and e.get("parent_call_id") == parent_call_id
        )
        loc_stage = "pre_agent_delegate_error"
        if bundle_obj is not None:
            loc_rep = localize_first_divergence(
                bundle_obj,
                session_id=session_id,
                call_id=parent_call_id,
                run_id=None,
            )
            loc_stage = loc_rep.divergence_stage
        return ToolAttributionReport(
            ok=child_starts == 0,
            attribution_kind="pre_launch_ssh_failure",
            session_id=session_id,
            divergence_stage=loc_stage,
            parent_call_id=parent_call_id,
            run_id=None,
            call_id=parent_call_id,
            tool_name="delegate",
            tool_event_id=str(ev["event_id"]) if ev.get("event_id") else None,
            tool_seq=int(ev["seq"]) if _is_pos_int(ev.get("seq")) else None,
            child_agent_started_count=child_starts,
            downstream_model_call_id=None,
            downstream_model_event_id=None,
            downstream_model_seq=None,
            replay_isolated_from_node_metrics=is_replay,
            error=None if child_starts == 0 else f"Unexpected {child_starts} child agent.started events.",
        )

    # Case B: Handle read attribution (strictly requiring explicit (run_id, call_id) on ambiguity).
    matches: list[dict[str, Any]] = []
    for ev in raw_events:
        if ev.get("kind") != "tool.finished":
            continue
        payload = _as_mapping(ev.get("payload"))
        t_name = str(payload.get("name") or "")
        if handle_name is not None and t_name != handle_name:
            continue
        if handle_name is None and "." not in t_name:
            continue
        if run_id is not None and ev.get("run_id") != run_id:
            continue
        if call_id is not None and ev.get("call_id") != call_id:
            continue
        matches.append(ev)

    if not matches:
        return ToolAttributionReport(
            ok=False,
            attribution_kind="not_found",
            session_id=session_id,
            divergence_stage=None,
            parent_call_id=parent_call_id,
            run_id=run_id,
            call_id=call_id,
            tool_name=handle_name,
            tool_event_id=None,
            tool_seq=None,
            child_agent_started_count=0,
            downstream_model_call_id=None,
            downstream_model_event_id=None,
            downstream_model_seq=None,
            replay_isolated_from_node_metrics=is_replay,
            error="No matching handle read found for specified filters.",
        )

    if len(matches) > 1:
        candidates = tuple(
            (
                str(m["run_id"]) if m.get("run_id") is not None else None,
                str(m["call_id"]) if m.get("call_id") is not None else None,
            )
            for m in matches
        )
        return ToolAttributionReport(
            ok=False,
            attribution_kind="ambiguous",
            session_id=session_id,
            divergence_stage=None,
            parent_call_id=parent_call_id,
            run_id=run_id,
            call_id=call_id,
            tool_name=handle_name,
            tool_event_id=None,
            tool_seq=None,
            child_agent_started_count=0,
            downstream_model_call_id=None,
            downstream_model_event_id=None,
            downstream_model_seq=None,
            replay_isolated_from_node_metrics=is_replay,
            candidate_matches=candidates,
            error="ambiguous_handle_read_requires_explicit_run_id_and_call_id",
        )

    chosen = matches[0]
    chosen_seq = int(chosen["seq"]) if _is_pos_int(chosen.get("seq")) else 0
    chosen_run_id = str(chosen["run_id"]) if chosen.get("run_id") is not None else None
    chosen_call_id = str(chosen["call_id"]) if chosen.get("call_id") is not None else None
    chosen_parent = str(chosen["parent_call_id"]) if chosen.get("parent_call_id") is not None else None
    chosen_name = str((chosen.get("payload") or {}).get("name") or "")

    # Locate the exact next model.finished in the SAME run_id after chosen_seq.
    downstream = next(
        (
            e
            for e in raw_events
            if e.get("kind") == "model.finished"
            and e.get("run_id") == chosen_run_id
            and _is_pos_int(e.get("seq"))
            and int(e["seq"]) > chosen_seq
        ),
        None,
    )

    loc_stage = "localized"
    if bundle_obj is not None and chosen_call_id is not None:
        loc_rep = localize_first_divergence(
            bundle_obj,
            session_id=session_id,
            run_id=chosen_run_id,
            call_id=chosen_call_id,
        )
        loc_stage = loc_rep.divergence_stage

    return ToolAttributionReport(
        ok=True,
        attribution_kind="handle_read",
        session_id=session_id,
        divergence_stage=loc_stage,
        parent_call_id=chosen_parent,
        run_id=chosen_run_id,
        call_id=chosen_call_id,
        tool_name=chosen_name,
        tool_event_id=str(chosen["event_id"]) if chosen.get("event_id") else None,
        tool_seq=chosen_seq if chosen_seq > 0 else None,
        child_agent_started_count=0,
        downstream_model_call_id=str(downstream["model_call_id"])
        if downstream and downstream.get("model_call_id")
        else None,
        downstream_model_event_id=str(downstream["event_id"])
        if downstream and downstream.get("event_id")
        else None,
        downstream_model_seq=int(downstream["seq"])
        if downstream and _is_pos_int(downstream.get("seq"))
        else None,
        replay_isolated_from_node_metrics=is_replay,
    )


# ---------------------------------------------------------------------------
# 4. Honest Missing-Action Proof vs Incomplete Range (07.3, O-07-T03)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MissingActionProof:
    """Fail-closed proof distinguishing genuinely absent action from incomplete observation range."""

    status: Literal["proven_absent", "present", "incomplete"]
    proven_absent: bool
    scope_kind: str
    scope_id: str
    required_action: str
    branch_rule: str
    execution_count: int
    proposal_count: int
    expected_seq_start: int
    expected_seq_end: int | None
    expected_event_count: int | None
    verified_first_seq: int | None
    verified_last_seq: int | None
    verified_first_event_id: str | None
    verified_last_event_id: str | None
    last_confirmed_seq: int | None
    last_confirmed_event_id: str | None
    extraction_verified: bool
    session_closed_seen: bool
    missing_seqs: tuple[int, ...]
    incomplete_reasons: tuple[str, ...]


def _extract_model_proposed_tools(payload: Mapping[str, Any]) -> list[str]:
    names: list[str] = []
    output = _as_mapping(payload.get("output"))
    for tc in _as_seq(output.get("tool_calls")):
        if isinstance(tc, Mapping) and isinstance(tc.get("name"), str):
            names.append(tc["name"])
    for otc in _as_seq(output.get("ollama_tool_calls")):
        if isinstance(otc, Mapping):
            fn = otc.get("function")
            if isinstance(fn, Mapping) and isinstance(fn.get("name"), str):
                names.append(fn["name"])
    return names


def prove_missing_required_action(
    raw_events: Sequence[Any],
    *,
    scope_kind: str,
    scope_id: str,
    required_action: str,
    branch_rule: str,
    expected_seq_start: int = 1,
    expected_seq_end: int | None = None,
    expected_first_event_id: str | None = None,
    expected_last_event_id: str | None = None,
    expected_event_count: int | None = None,
    extraction_verified: bool = False,
    expected_terminal_kind: str | None = None,
) -> MissingActionProof:
    """Prove whether ``required_action`` was genuinely omitted across a verified complete range.

    CRITICAL (``07.3``, ``O-07-T03``):
    - Inspects RAW events BEFORE normalization so missing/synthesized ``event_id`` or ``seq``
      are ALWAYS rejected (unlike ``verify_scope_completeness`` which synthesizes defaults!).
    - ``session.closed`` alone NEVER proves absence of earlier events.
    - Distinguishes model tool-call proposals (``model.finished``) from executed ``tool.finished``.
    """
    verify_scope_completeness = _load_eval_results().verify_scope_completeness

    reasons: list[str] = []
    scoped_raw: list[dict[str, Any]] = []
    missing_raw_id_count = 0
    missing_raw_seq_count = 0
    session_closed_seen = False

    for item in raw_events:
        ev = _event_to_mapping(item)
        ev_sk = ev.get("scope_kind")
        ev_si = ev.get("scope_id")
        if ev_sk is not None and str(ev_sk) != scope_kind:
            continue
        if ev_si is not None and str(ev_si) != scope_id:
            continue

        if ev.get("kind") == "session.closed":
            session_closed_seen = True

        raw_eid = ev.get("event_id")
        raw_seq = ev.get("seq")
        if not isinstance(raw_eid, str) or not raw_eid.strip():
            missing_raw_id_count += 1
        if not _is_pos_int(raw_seq):
            missing_raw_seq_count += 1

        scoped_raw.append(ev)

    if missing_raw_id_count > 0:
        reasons.append(f"missing_raw_event_id:{missing_raw_id_count}")
    if missing_raw_seq_count > 0:
        reasons.append(f"missing_raw_seq:{missing_raw_seq_count}")
    if extraction_verified is not True:
        reasons.append("extraction_not_verified")
    if expected_seq_end is None:
        reasons.append("missing_expected_seq_end")
    if expected_event_count is None:
        reasons.append("missing_expected_event_count")

    # Separate events that have valid raw (event_id, seq) for contiguity & edge inspection.
    valid_raw: list[dict[str, Any]] = []
    seen_sig_by_id: dict[str, str] = {}
    for ev in scoped_raw:
        if (
            not isinstance(ev.get("event_id"), str)
            or not ev["event_id"].strip()
            or not _is_pos_int(ev.get("seq"))
        ):
            continue
        eid = str(ev["event_id"])
        sig = _canonical_json(
            {
                "scope_kind": ev.get("scope_kind") or scope_kind,
                "scope_id": ev.get("scope_id") or scope_id,
                "seq": int(ev["seq"]),
                "kind": ev.get("kind"),
                "payload": ev.get("payload") or {},
            }
        )
        if eid in seen_sig_by_id:
            if seen_sig_by_id[eid] != sig:
                reasons.append(f"event_id_payload_conflict:{eid}")
            continue
        seen_sig_by_id[eid] = sig
        valid_raw.append(ev)

    valid_raw.sort(key=lambda e: (int(e["seq"]), str(e["event_id"])))

    # Compute last confirmed contiguous seq starting from expected_seq_start BEFORE first gap.
    by_seq: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for ev in valid_raw:
        by_seq[int(ev["seq"])].append(ev)

    last_confirmed_seq: int | None = None
    last_confirmed_event_id: str | None = None
    cursor = expected_seq_start
    while cursor in by_seq and len(by_seq[cursor]) == 1:
        last_confirmed_seq = cursor
        last_confirmed_event_id = str(by_seq[cursor][0]["event_id"])
        cursor += 1

    # Count proposals vs actual executions across all raw events.
    proposal_count = 0
    execution_count = 0
    for ev in scoped_raw:
        kind = str(ev.get("kind") or "")
        payload = _as_mapping(ev.get("payload"))
        if kind == "model.finished":
            for proposed_name in _extract_model_proposed_tools(payload):
                if proposed_name == required_action:
                    proposal_count += 1
        elif (
            kind == "tool.finished"
            and payload.get("name") == required_action
            and payload.get("executed", True) is not False
            and payload.get("outcome") != "rejected"
        ):
            execution_count += 1

    # Run Group E's verify_scope_completeness strictly on validated raw events with explicit bounds.
    scope_proof = verify_scope_completeness(
        scope_kind,
        scope_id,
        valid_raw,
        expected_start_seq=expected_seq_start,
        expected_end_seq=expected_seq_end,
        expected_event_count=expected_event_count,
        expected_terminal_kind=expected_terminal_kind,
        range_extraction_confirmed=bool(extraction_verified),
    )

    if not scope_proof.complete and scope_proof.reason:
        reasons.append(scope_proof.reason)

    verified_first_seq = scope_proof.first_seq
    verified_last_seq = scope_proof.last_seq
    verified_first_eid = scope_proof.first_event_id
    verified_last_eid = scope_proof.last_event_id

    if expected_first_event_id is not None and verified_first_eid != expected_first_event_id:
        reasons.append(
            f"first_event_id_mismatch:{verified_first_eid!r}!=expected:{expected_first_event_id!r}"
        )
    if expected_last_event_id is not None and verified_last_eid != expected_last_event_id:
        reasons.append(f"last_event_id_mismatch:{verified_last_eid!r}!=expected:{expected_last_event_id!r}")
    if expected_seq_end is not None and verified_last_seq != expected_seq_end:
        reasons.append(f"end_seq_mismatch:{verified_last_seq}!={expected_seq_end}")

    dedup_reasons = tuple(dict.fromkeys(reasons))
    range_verified = len(dedup_reasons) == 0 and scope_proof.complete

    if execution_count > 0:
        status: Literal["proven_absent", "present", "incomplete"] = "present"
        proven_absent = False
    elif range_verified:
        status = "proven_absent"
        proven_absent = True
    else:
        status = "incomplete"
        proven_absent = False

    return MissingActionProof(
        status=status,
        proven_absent=proven_absent,
        scope_kind=scope_kind,
        scope_id=scope_id,
        required_action=required_action,
        branch_rule=branch_rule,
        execution_count=execution_count,
        proposal_count=proposal_count,
        expected_seq_start=expected_seq_start,
        expected_seq_end=expected_seq_end,
        expected_event_count=expected_event_count,
        verified_first_seq=verified_first_seq,
        verified_last_seq=verified_last_seq,
        verified_first_event_id=verified_first_eid,
        verified_last_event_id=verified_last_eid,
        last_confirmed_seq=last_confirmed_seq,
        last_confirmed_event_id=last_confirmed_event_id,
        extraction_verified=bool(extraction_verified),
        session_closed_seen=session_closed_seen,
        missing_seqs=scope_proof.missing_seqs,
        incomplete_reasons=dedup_reasons,
    )


# ---------------------------------------------------------------------------
# 5. Keyed R1 Manual Judge Verification Audit (07.4, O-07-T09)
# ---------------------------------------------------------------------------

ManualReviewDecision = Literal["pending_human_review", "verified_agree", "verified_disagree"]


@dataclass(frozen=True)
class R1VerdictKey:
    """Full 11-field R1 manual verification key preventing duplicate-row coverage inflation."""

    dataset: str
    split: str
    cycle_id: str
    test_id: str
    test_hash: str | None
    variant: str
    repeat: int
    seed: int | None
    tact: int | None
    rubric_version: str
    verdict_version: str

    def canonical_tuple(self) -> tuple[Any, ...]:
        return (
            self.dataset,
            self.split,
            self.cycle_id,
            self.test_id,
            self.test_hash or "",
            self.variant,
            self.repeat,
            self.seed if self.seed is not None else -1,
            self.tact if self.tact is not None else -1,
            self.rubric_version,
            self.verdict_version,
        )


@dataclass(frozen=True)
class ManualVerificationEntry:
    """Human verification record strictly separate from the judge verdict itself."""

    key: R1VerdictKey
    review_status: ManualReviewDecision
    reviewer: str | None = None
    rationale: str | None = None
    reviewed_at: str | None = None


@dataclass(frozen=True)
class R1ManualAuditReport:
    """Keyed R1 manual verification coverage audit report."""

    expected_total: int
    exported_unique: int
    verified_unique: int
    verified_agree: int
    verified_disagree: int
    pending_unique: int
    duplicate_keys: tuple[R1VerdictKey, ...]
    duplicate_counts: dict[str, int]
    missing_keys: tuple[R1VerdictKey, ...]
    unexpected_keys: tuple[R1VerdictKey, ...]
    invalid_entries: tuple[str, ...]
    complete: bool
    coverage_fraction: str


def _coerce_r1_key(raw: R1VerdictKey | Mapping[str, Any]) -> R1VerdictKey:
    if isinstance(raw, R1VerdictKey):
        return raw
    src = raw["full_key"] if isinstance(raw.get("full_key"), Mapping) else raw
    split_val = src["split"] if ("split" in src and src["split"] is not None) else src["slice"]
    raw_tact = src.get("tact") if "tact" in src else src.get("turn_index")
    rubric_ver = (
        src.get("rubric_version")
        if src.get("rubric_version") is not None
        else (
            src.get("rubric_id")
            if src.get("rubric_id") is not None
            else (src.get("rubric") if src.get("rubric") is not None else src["rubric_hash"])
        )
    )
    return R1VerdictKey(
        dataset=str(src["dataset"]),
        split=str(split_val),
        cycle_id=str(src["cycle_id"]),
        test_id=str(src["test_id"]),
        test_hash=str(src["test_hash"]) if src.get("test_hash") is not None else None,
        variant=str(src["variant"]),
        repeat=int(src["repeat"]),
        seed=int(src["seed"]) if _is_non_neg_int(src.get("seed")) else None,
        tact=int(raw_tact) if _is_pos_int(raw_tact) else None,
        rubric_version=str(rubric_ver),
        verdict_version=str(src["verdict_version"]),
    )


def _coerce_manual_entry(raw: ManualVerificationEntry | Mapping[str, Any]) -> ManualVerificationEntry:
    if isinstance(raw, ManualVerificationEntry):
        return raw
    key_src = (
        raw["key"]
        if isinstance(raw.get("key"), (R1VerdictKey, Mapping))
        else (raw["full_key"] if isinstance(raw.get("full_key"), Mapping) else raw)
    )
    key_obj = _coerce_r1_key(key_src)
    hr = _as_mapping(raw.get("human_review"))
    raw_status = (
        raw.get("review_status")
        or raw.get("manual_review_status")
        or hr.get("manual_review_status")
        or "pending_human_review"
    )
    status = "pending_human_review" if str(raw_status) == "pending" else str(raw_status)
    reviewer_raw = (
        raw.get("reviewer")
        if raw.get("reviewer") is not None
        else (raw.get("manual_reviewer") if raw.get("manual_reviewer") is not None else hr.get("reviewer"))
    )
    rationale_raw: Any = None
    for rkey in ("rationale", "note", "review_basis", "manual_review_note"):
        if raw.get(rkey) is not None:
            rationale_raw = raw.get(rkey)
            break
    if rationale_raw is None and hr.get("review_basis") is not None:
        rationale_raw = hr.get("review_basis")
    reviewed_at_raw = raw.get("reviewed_at") if raw.get("reviewed_at") is not None else hr.get("reviewed_at")
    return ManualVerificationEntry(
        key=key_obj,
        review_status=status,  # type: ignore[arg-type]
        reviewer=str(reviewer_raw) if reviewer_raw is not None else None,
        rationale=str(rationale_raw) if rationale_raw is not None else None,
        reviewed_at=str(reviewed_at_raw) if reviewed_at_raw is not None else None,
    )


def audit_r1_manual_verification_by_key(
    expected_verdicts: Sequence[R1VerdictKey | Mapping[str, Any]],
    manual_entries: Sequence[ManualVerificationEntry | Mapping[str, Any]],
) -> R1ManualAuditReport:
    """Audit R1 manual judge verification strictly by full 11-field key (``07.4``, ``O-07-T09``).

    Detects duplicate reviews on one verdict (e.g. duplicate A + missing B -> ``1/2``,
    ``complete=False``), requires ``verified_agree | verified_disagree`` with separate reviewer
    metadata, and refuses to inflate coverage with duplicate or invalid entries.
    """
    exp_keys = [_coerce_r1_key(v) for v in expected_verdicts]
    exp_counts = Counter(exp_keys)
    exp_set = set(exp_counts.keys())

    entries = [_coerce_manual_entry(e) for e in manual_entries]
    entry_key_counts = Counter(e.key for e in entries)

    dup_keys = tuple(
        sorted(
            (k for k, c in entry_key_counts.items() if c > 1),
            key=lambda k: k.canonical_tuple(),
        )
    )
    dup_counts = {str(k.canonical_tuple()): entry_key_counts[k] for k in dup_keys}

    invalid_entries: list[str] = []
    if any(c > 1 for c in exp_counts.values()):
        invalid_entries.append("expected_verdicts_contains_duplicate_keys")

    by_key: dict[R1VerdictKey, list[ManualVerificationEntry]] = defaultdict(list)
    for entry in entries:
        by_key[entry.key].append(entry)

    unexpected_keys = tuple(
        sorted((k for k in by_key if k not in exp_set), key=lambda k: k.canonical_tuple())
    )
    missing_keys = tuple(sorted((k for k in exp_set if k not in by_key), key=lambda k: k.canonical_tuple()))

    verified_agree = 0
    verified_disagree = 0
    verified_unique = 0

    for k in sorted(exp_set, key=lambda x: x.canonical_tuple()):
        k_entries = by_key.get(k)
        if not k_entries:
            continue
        # Validate every entry for this key
        valid_verified_statuses: list[str] = []
        for idx_e, ent in enumerate(k_entries):
            if ent.review_status not in ("pending_human_review", "verified_agree", "verified_disagree"):
                invalid_entries.append(f"invalid_review_status:{k.test_id}:{ent.review_status}")
                continue
            if ent.review_status in ("verified_agree", "verified_disagree"):
                if not ent.reviewer or not ent.reviewer.strip():
                    invalid_entries.append(f"missing_reviewer:{k.test_id}#{idx_e}")
                    continue
                if not ent.rationale or not ent.rationale.strip():
                    invalid_entries.append(f"missing_rationale:{k.test_id}#{idx_e}")
                    continue
                valid_verified_statuses.append(ent.review_status)

        unique_verified_statuses = set(valid_verified_statuses)
        if len(unique_verified_statuses) > 1:
            invalid_entries.append(f"conflicting_duplicate_reviews:{k.test_id}")
        elif len(unique_verified_statuses) == 1:
            chosen = next(iter(unique_verified_statuses))
            verified_unique += 1
            if chosen == "verified_agree":
                verified_agree += 1
            else:
                verified_disagree += 1

    expected_total = len(exp_set)
    exported_unique = len(exp_set & set(by_key.keys()))
    pending_unique = max(0, expected_total - verified_unique)
    complete = (
        expected_total > 0
        and verified_unique == expected_total
        and len(dup_keys) == 0
        and len(missing_keys) == 0
        and len(unexpected_keys) == 0
        and len(invalid_entries) == 0
    )
    return R1ManualAuditReport(
        expected_total=expected_total,
        exported_unique=exported_unique,
        verified_unique=verified_unique,
        verified_agree=verified_agree,
        verified_disagree=verified_disagree,
        pending_unique=pending_unique,
        duplicate_keys=dup_keys,
        duplicate_counts=dup_counts,
        missing_keys=missing_keys,
        unexpected_keys=unexpected_keys,
        invalid_entries=tuple(invalid_entries),
        complete=complete,
        coverage_fraction=f"{verified_unique}/{expected_total}",
    )


# ---------------------------------------------------------------------------
# 6. Google SRE Incident Postmortem Without Fabricated State (07.5, O-07-T07)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FallbackLogEntry:
    """Correlated ``system.error.fallback`` entry with ``event_id=None`` and ``seq=None`` preserved."""

    ts_utc: str
    env: str
    scope_kind: str | None
    scope_id: str | None
    step: str
    cause: str
    exception_type: str | None
    storage_error_type: str | None
    needs_reconciliation: bool
    request_id: str | None = None
    trace_id: str | None = None
    series_id: str | None = None
    event_id: None = None
    seq: None = None


@dataclass(frozen=True)
class RecoveryControlCheck:
    """Post-recovery control request write verification proving SQLite writes truly recovered."""

    performed: bool
    write_succeeded: bool
    control_request_id: str | None = None
    scope_kind: str | None = None
    scope_id: str | None = None
    persisted_event_id: str | None = None
    persisted_seq: int | None = None
    verified_at_utc: str | None = None
    note: str | None = None

    @property
    def confirmed(self) -> bool:
        return (
            self.performed is True
            and self.write_succeeded is True
            and isinstance(self.persisted_event_id, str)
            and bool(self.persisted_event_id.strip())
            and _is_pos_int(self.persisted_seq)
        )


@dataclass(frozen=True)
class IncidentTimelineEntry:
    """Single chronological entry in an SRE incident postmortem timeline."""

    ts_utc: str
    source: Literal["fallback_log", "sqlite", "operator", "control_check"]
    step: str
    summary: str
    request_id: str | None = None
    trace_id: str | None = None
    scope_kind: str | None = None
    scope_id: str | None = None
    event_id: str | None = None
    seq: int | None = None
    owner: str | None = None

    @property
    def scope_label(self) -> str | None:
        if self.scope_kind and self.scope_id:
            return f"{self.scope_kind}:{self.scope_id}"
        return self.scope_id or self.scope_kind


@dataclass(frozen=True)
class IncidentImpactWindow:
    """O-05 bounded impact window distinguishing confirmed minimum affected from unknown outage gap."""

    window_start_utc: str
    window_end_utc: str
    confirmed_minimum_affected: int
    affected_request_ids: tuple[str, ...]
    affected_scope_ids: tuple[str, ...]
    unclosed_session_ids: tuple[str, ...]
    unknown_gap_count: int | None
    unknown_gap_reason: str | None
    lost_outcome_fabricated: Literal[False] = False


@dataclass(frozen=True)
class IncidentPostmortem:
    """Google SRE incident postmortem without fabricated journal IDs or unverified recovery claims."""

    incident_id: str
    title: str
    signal: str
    env: Literal["eval", "client", "stand"]
    owner: str
    is_training_drill: bool
    client_local_only: bool
    period_start_utc: str
    period_end_utc: str
    detection: str
    impact: IncidentImpactWindow
    correlated_fallback_entries: tuple[FallbackLogEntry, ...]
    correlated_sqlite_event_ids: tuple[str, ...]
    uncorrelated_fallback_count: int
    timeline: tuple[IncidentTimelineEntry, ...]
    root_cause_status: Literal["fact", "hypothesis", "verified_cause", "incomplete"]
    root_cause_summary: str
    mitigation_steps: tuple[str, ...]
    recovery_check: RecoveryControlCheck
    recovery_confirmed: bool
    recovery_unconfirmed_reason: str | None
    prevention_actions: tuple[str, ...]
    related_defect_case_ids: tuple[str, ...]
    open_gaps: tuple[str, ...]
    excluded_from_eval_shares: Literal[True] = True


def build_incident_postmortem(
    *,
    incident_id: str,
    title: str,
    signal: str,
    env: Literal["eval", "client", "stand"],
    owner: str,
    period_start_utc: str,
    period_end_utc: str,
    detection: str,
    fallback_logs: Sequence[Mapping[str, Any]],
    sqlite_events: Sequence[Any],
    recovery_control: RecoveryControlCheck | None = None,
    mitigation_steps: Sequence[str] = (),
    prevention_actions: Sequence[str] = (),
    related_defect_case_ids: Sequence[str] = (),
    operator_events: Sequence[IncidentTimelineEntry] = (),
    root_cause_status: Literal["fact", "hypothesis", "verified_cause", "incomplete"] = "fact",
    root_cause_summary: str | None = None,
    is_training_drill: bool = False,
    client_local_only: bool | None = None,
    unknown_gap_reason: str | None = None,
) -> IncidentPostmortem:
    """Correlate ``system.error.fallback`` JSON logs with SQLite journal events (``07.5``, ``O-07-T07``).

    Guarantees:
    - Never fabricates ``event_id``, ``seq``, or ``session.closed`` for fallback logs or unclosed sessions.
    - Marks ``recovery_confirmed=True`` ONLY when ``recovery_control`` proves a post-recovery write
      persisted with a real ``event_id`` and positive integer ``seq``.
    - Forces ``client_local_only=True`` whenever ``env == "client"`` and always sets
      ``excluded_from_eval_shares=True``.
    """
    eff_client_local = True if env == "client" else bool(client_local_only or False)

    norm_sqlite = [_event_to_mapping(ev) for ev in sqlite_events]
    sqlite_by_scope: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    sqlite_by_trace: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sqlite_by_request: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for ev in norm_sqlite:
        sk = str(ev.get("scope_kind") or "session")
        si = str(ev.get("scope_id") or "")
        if si:
            sqlite_by_scope[(sk, si)].append(ev)
        tid = ev.get("trace_id")
        if isinstance(tid, str) and tid:
            sqlite_by_trace[tid].append(ev)
        payload = _as_mapping(ev.get("payload"))
        rid = ev.get("request_id") or payload.get("request_id")
        if isinstance(rid, str) and rid:
            sqlite_by_request[rid].append(ev)

    correlated_fallbacks: list[FallbackLogEntry] = []
    correlated_sqlite_ids: set[str] = set()
    uncorrelated_count = 0
    affected_requests: set[str] = set()
    affected_scopes: set[str] = set()
    timeline: list[IncidentTimelineEntry] = []
    open_gaps: list[str] = []

    for raw_fb in fallback_logs:
        if raw_fb.get("event") not in (None, "system.error.fallback"):
            continue
        ctx = _as_mapping(raw_fb.get("context"))
        fb_scope_kind = str(raw_fb["scope_kind"]) if raw_fb.get("scope_kind") else None
        fb_scope_id = str(raw_fb["scope_id"]) if raw_fb.get("scope_id") else None
        fb_req_id = (
            str(raw_fb["request_id"])
            if raw_fb.get("request_id")
            else (str(ctx["request_id"]) if ctx.get("request_id") else None)
        )
        fb_trace_id = (
            str(raw_fb["trace_id"])
            if raw_fb.get("trace_id")
            else (str(ctx["trace_id"]) if ctx.get("trace_id") else None)
        )
        entry = FallbackLogEntry(
            ts_utc=str(raw_fb.get("ts") or raw_fb.get("ts_utc") or period_start_utc),
            env=str(raw_fb.get("env") or env),
            scope_kind=fb_scope_kind,
            scope_id=fb_scope_id,
            step=str(raw_fb.get("step") or "unknown_step"),
            cause=str(raw_fb.get("cause") or raw_fb.get("detail") or "storage_write_failed"),
            exception_type=str(raw_fb["exception_type"]) if raw_fb.get("exception_type") else None,
            storage_error_type=str(raw_fb["storage_error_type"])
            if raw_fb.get("storage_error_type")
            else None,
            needs_reconciliation=bool(raw_fb.get("needs_reconciliation", True)),
            request_id=fb_req_id,
            trace_id=fb_trace_id,
            series_id=str(raw_fb["series_id"]) if raw_fb.get("series_id") else None,
            event_id=None,
            seq=None,
        )
        correlated_fallbacks.append(entry)
        if fb_req_id:
            affected_requests.add(fb_req_id)
        if fb_scope_id:
            affected_scopes.add(fb_scope_id)

        matched_ev_list: list[dict[str, Any]] = []
        if fb_req_id and fb_req_id in sqlite_by_request:
            matched_ev_list.extend(sqlite_by_request[fb_req_id])
        if fb_trace_id and fb_trace_id in sqlite_by_trace:
            matched_ev_list.extend(sqlite_by_trace[fb_trace_id])
        if fb_scope_kind and fb_scope_id and (fb_scope_kind, fb_scope_id) in sqlite_by_scope:
            matched_ev_list.extend(sqlite_by_scope[(fb_scope_kind, fb_scope_id)])

        if matched_ev_list:
            for mev in matched_ev_list:
                if isinstance(mev.get("event_id"), str) and mev["event_id"]:
                    correlated_sqlite_ids.add(mev["event_id"])
        else:
            uncorrelated_count += 1
            open_gaps.append(
                f"Fallback entry at {entry.ts_utc} (step={entry.step}) has no matching persisted SQLite rows."
            )

        timeline.append(
            IncidentTimelineEntry(
                ts_utc=entry.ts_utc,
                source="fallback_log",
                step=entry.step,
                summary=(
                    f"system.error.fallback ({entry.storage_error_type or 'StorageError'}): "
                    f"{entry.cause} [persisted=False; event_id=null; seq=null]"
                ),
                request_id=entry.request_id,
                trace_id=entry.trace_id,
                scope_kind=entry.scope_kind,
                scope_id=entry.scope_id,
                event_id=None,
                seq=None,
                owner=owner,
            )
        )

    # Identify unclosed sessions in SQLite without fabricating session.closed.
    unclosed_sessions: list[str] = []
    for (sk, si), evs in sorted(sqlite_by_scope.items()):
        if sk != "session":
            continue
        has_closed = any(e.get("kind") == "session.closed" for e in evs)
        if not has_closed:
            unclosed_sessions.append(si)
            affected_scopes.add(si)
            open_gaps.append(
                f"Session {si} has no persisted session.closed event; lost terminal outcome not fabricated."
            )
        for ev in evs:
            eid = ev.get("event_id")
            if isinstance(eid, str) and eid in correlated_sqlite_ids:
                timeline.append(
                    IncidentTimelineEntry(
                        ts_utc=str(ev.get("ts") or period_start_utc),
                        source="sqlite",
                        step=str(ev.get("kind") or "sqlite_event"),
                        summary=f"Persisted SQLite event kind={ev.get('kind')} at seq={ev.get('seq')}",
                        request_id=str(ev["request_id"]) if ev.get("request_id") else None,
                        trace_id=str(ev["trace_id"]) if ev.get("trace_id") else None,
                        scope_kind=sk,
                        scope_id=si,
                        event_id=eid,
                        seq=int(ev["seq"]) if _is_pos_int(ev.get("seq")) else None,
                        owner=owner,
                    )
                )

    timeline.extend(operator_events)

    eff_recovery = recovery_control or RecoveryControlCheck(performed=False, write_succeeded=False)
    recovery_confirmed = eff_recovery.confirmed
    recovery_unconfirmed_reason: str | None = None
    if recovery_confirmed:
        timeline.append(
            IncidentTimelineEntry(
                ts_utc=eff_recovery.verified_at_utc or period_end_utc,
                source="control_check",
                step="post_recovery_control_write",
                summary=(
                    f"Verified post-recovery control request write persisted "
                    f"(event_id={eff_recovery.persisted_event_id}, seq={eff_recovery.persisted_seq})."
                ),
                request_id=eff_recovery.control_request_id,
                scope_kind=eff_recovery.scope_kind,
                scope_id=eff_recovery.scope_id,
                event_id=eff_recovery.persisted_event_id,
                seq=eff_recovery.persisted_seq,
                owner=owner,
            )
        )
    else:
        if not eff_recovery.performed:
            recovery_unconfirmed_reason = "no_post_recovery_control_write_performed"
        elif not eff_recovery.write_succeeded:
            recovery_unconfirmed_reason = "post_recovery_control_write_failed"
        else:
            recovery_unconfirmed_reason = "post_recovery_control_write_missing_persisted_event_id_or_seq"
        open_gaps.append(f"Recovery unconfirmed: {recovery_unconfirmed_reason}")

    timeline.sort(
        key=lambda t: (
            t.ts_utc,
            {"sqlite": 0, "fallback_log": 1, "operator": 2, "control_check": 3}[t.source],
            t.seq if t.seq is not None else -1,
            t.step,
        )
    )

    confirmed_min = len(affected_requests | affected_scopes)
    eff_unknown_reason = unknown_gap_reason
    if eff_unknown_reason is None:
        if correlated_fallbacks or unclosed_sessions:
            eff_unknown_reason = "SQLite write outage prevented persisting all failing requests; exact unrecorded count unknown."
        else:
            eff_unknown_reason = "no_unknown_gap_observed"
    unknown_gap_count: int | None = None if (correlated_fallbacks or unclosed_sessions) else 0

    if root_cause_summary is None:
        if correlated_fallbacks:
            first_fb = correlated_fallbacks[0]
            root_cause_summary = (
                f"SQLite persistence failed at step={first_fb.step} "
                f"({first_fb.storage_error_type or 'StorageError'}): {first_fb.cause}"
            )
        else:
            root_cause_summary = "Root cause under investigation; no fallback error entries attached."

    impact = IncidentImpactWindow(
        window_start_utc=period_start_utc,
        window_end_utc=period_end_utc,
        confirmed_minimum_affected=confirmed_min,
        affected_request_ids=tuple(sorted(affected_requests)),
        affected_scope_ids=tuple(sorted(affected_scopes)),
        unclosed_session_ids=tuple(sorted(unclosed_sessions)),
        unknown_gap_count=unknown_gap_count,
        unknown_gap_reason=eff_unknown_reason,
        lost_outcome_fabricated=False,
    )

    return IncidentPostmortem(
        incident_id=incident_id,
        title=title,
        signal=signal,
        env=env,
        owner=owner,
        is_training_drill=is_training_drill,
        client_local_only=eff_client_local,
        period_start_utc=period_start_utc,
        period_end_utc=period_end_utc,
        detection=detection,
        impact=impact,
        correlated_fallback_entries=tuple(correlated_fallbacks),
        correlated_sqlite_event_ids=tuple(sorted(correlated_sqlite_ids)),
        uncorrelated_fallback_count=uncorrelated_count,
        timeline=tuple(timeline),
        root_cause_status=root_cause_status,
        root_cause_summary=root_cause_summary,
        mitigation_steps=tuple(mitigation_steps),
        recovery_check=eff_recovery,
        recovery_confirmed=recovery_confirmed,
        recovery_unconfirmed_reason=recovery_unconfirmed_reason,
        prevention_actions=tuple(prevention_actions),
        related_defect_case_ids=tuple(sorted(set(related_defect_case_ids))),
        open_gaps=tuple(dict.fromkeys(open_gaps)),
        excluded_from_eval_shares=True,
    )


# ---------------------------------------------------------------------------
# 7. Closed/Holdout Disclosure Guard, Public Row Firewall & Leak Scanner (07.6, 07b, T08)
# ---------------------------------------------------------------------------


def _normalize_allowed_pairs(
    allowed_pairs: Collection[tuple[str, str]] | Mapping[str, str] | None,
) -> frozenset[tuple[str, str]]:
    if not allowed_pairs:
        return frozenset()
    if isinstance(allowed_pairs, Mapping):
        return frozenset((str(k), str(v)) for k, v in allowed_pairs.items())
    out: set[tuple[str, str]] = set()
    for pair in allowed_pairs:
        if isinstance(pair, tuple) and len(pair) == 2:
            out.add((str(pair[0]), str(pair[1])))
    return frozenset(out)


class PublicHoldoutOutcomeRow(BaseModel):
    """Strict allowlisted public row for a closed holdout case (``07b``, ``O-07-T08``).

    Requires non-empty ``context={"allowed_pairs": ...}`` and verifies exact
    ``(public_id, outcome)`` membership + absence of secrets/IPs/forbidden markers.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    public_id: str
    outcome: Literal["pass", "fail", "incomplete"]

    @model_validator(mode="after")
    def _validate_against_allowed_registry(self, info: ValidationInfo) -> PublicHoldoutOutcomeRow:
        ctx = info.context
        allowed = (
            _normalize_allowed_pairs(ctx.get("allowed_pairs")) if isinstance(ctx, Mapping) else frozenset()
        )
        if not allowed:
            raise ValueError("missing_or_empty_allowed_registry")
        if not is_safe_technical_id(self.public_id):
            raise ValueError("unsafe_public_id")
        if contains_secret_or_forbidden_material(self.public_id, check_ipv4=True):
            raise ValueError("forbidden_material_in_public_id")
        forbidden_markers = _as_seq(ctx.get("forbidden_markers")) if isinstance(ctx, Mapping) else ()
        lowered_id = self.public_id.lower()
        for marker in forbidden_markers:
            if isinstance(marker, str) and marker and marker.lower() in lowered_id:
                raise ValueError("forbidden_marker_in_public_id")
        if (self.public_id, self.outcome) not in allowed:
            raise ValueError("pair_not_in_allowed_registry")
        return self


@dataclass(frozen=True)
class RejectedPublicRowRecord:
    """Safe rejection record emitting ONLY a constant error code (never input payload or ``.errors()``)."""

    index: int
    error_code: str = PUBLIC_ROW_VALIDATION_ERROR_CODE


@dataclass(frozen=True)
class PublicRowFirewallResult:
    """Output of ``validate_public_holdout_rows`` separating accepted dicts from safe rejection codes."""

    accepted_rows: tuple[dict[str, str], ...]
    rejected_records: tuple[RejectedPublicRowRecord, ...]
    rejected_count: int


def validate_public_holdout_rows(
    raw_rows: Sequence[Mapping[str, Any]],
    *,
    allowed_pairs: Collection[tuple[str, str]] | Mapping[str, str] | None,
    forbidden_markers: Sequence[str] = (),
) -> PublicRowFirewallResult:
    """Validate candidate public holdout rows without leaking Pydantic ``.errors()`` or raw input."""
    accepted: list[dict[str, str]] = []
    rejected: list[RejectedPublicRowRecord] = []
    ctx: dict[str, Any] = {
        "allowed_pairs": allowed_pairs,
        "forbidden_markers": tuple(forbidden_markers),
    }

    for idx, row in enumerate(raw_rows):
        if not isinstance(row, Mapping):
            rejected.append(RejectedPublicRowRecord(index=idx, error_code=PUBLIC_ROW_VALIDATION_ERROR_CODE))
            continue
        try:
            validated = PublicHoldoutOutcomeRow.model_validate(dict(row), context=ctx)
        except ValidationError:
            # NEVER forward exc.errors(), str(exc), or input values into public logs!
            rejected.append(RejectedPublicRowRecord(index=idx, error_code=PUBLIC_ROW_VALIDATION_ERROR_CODE))
            continue
        dumped = validated.model_dump(include={"public_id", "outcome"})
        accepted.append({"public_id": str(dumped["public_id"]), "outcome": str(dumped["outcome"])})

    accepted.sort(key=lambda r: (r["public_id"], r["outcome"]))
    return PublicRowFirewallResult(
        accepted_rows=tuple(accepted),
        rejected_records=tuple(rejected),
        rejected_count=len(rejected),
    )


@dataclass(frozen=True)
class DisclosureEvent:
    """Immutable audit log entry separating independent evaluation from tuning disclosure."""

    event_kind: Literal["evaluation", "tuning_disclosure"]
    case_id: str
    family_id: str
    test_hash: str
    actor: str
    ts_utc: str
    detail: str


@dataclass(frozen=True)
class HoldoutCandidate:
    """Candidate test case proposed for inclusion in a new independent holdout slice."""

    case_id: str
    family_id: str
    test_hash: str
    parent_case_id: str | None = None


@dataclass(frozen=True)
class HoldoutRejection:
    """Reason why a candidate was rejected from a new independent holdout slice."""

    case_id: str
    family_id: str
    reason: Literal[
        "disclosed_case_id",
        "disclosed_family_id",
        "disclosed_test_hash",
        "derived_from_disclosed_case",
    ]


@dataclass(frozen=True)
class HoldoutSliceValidationResult:
    """Result of validating candidates for a new independent holdout slice against ``DisclosureRegistry``."""

    ok: bool
    accepted_case_ids: tuple[str, ...]
    rejected: tuple[HoldoutRejection, ...]


class DisclosureRegistry:
    """Tracks evaluation access separately from tuning disclosures and guards future holdout slices."""

    def __init__(self) -> None:
        self._evaluation_events: list[DisclosureEvent] = []
        self._tuning_disclosure_events: list[DisclosureEvent] = []
        self._disclosed_case_ids: set[str] = set()
        self._disclosed_family_ids: set[str] = set()
        self._disclosed_test_hashes: set[str] = set()

    @property
    def evaluation_events(self) -> tuple[DisclosureEvent, ...]:
        return tuple(self._evaluation_events)

    @property
    def tuning_disclosure_events(self) -> tuple[DisclosureEvent, ...]:
        return tuple(self._tuning_disclosure_events)

    @property
    def disclosed_case_ids(self) -> frozenset[str]:
        return frozenset(self._disclosed_case_ids)

    @property
    def disclosed_family_ids(self) -> frozenset[str]:
        return frozenset(self._disclosed_family_ids)

    def record_evaluation(
        self,
        *,
        case_id: str,
        family_id: str,
        test_hash: str,
        actor: str,
        ts_utc: str,
        cycle_id: str,
    ) -> DisclosureEvent:
        """Record closed holdout evaluation access (does NOT disclose the case for tuning)."""
        ev = DisclosureEvent(
            event_kind="evaluation",
            case_id=case_id,
            family_id=family_id,
            test_hash=test_hash,
            actor=actor,
            ts_utc=ts_utc,
            detail=f"cycle={cycle_id}",
        )
        self._evaluation_events.append(ev)
        return ev

    def record_tuning_disclosure(
        self,
        *,
        case_id: str,
        family_id: str,
        test_hash: str,
        actor: str,
        ts_utc: str,
        reason: str,
    ) -> DisclosureEvent:
        """Record that a closed holdout case was used for tuning, disqualifying it and its family."""
        ev = DisclosureEvent(
            event_kind="tuning_disclosure",
            case_id=case_id,
            family_id=family_id,
            test_hash=test_hash,
            actor=actor,
            ts_utc=ts_utc,
            detail=reason,
        )
        self._tuning_disclosure_events.append(ev)
        self._disclosed_case_ids.add(case_id)
        self._disclosed_family_ids.add(family_id)
        self._disclosed_test_hashes.add(test_hash)
        return ev

    def is_disclosed(
        self,
        *,
        case_id: str | None = None,
        family_id: str | None = None,
        test_hash: str | None = None,
    ) -> bool:
        if case_id is not None and case_id in self._disclosed_case_ids:
            return True
        if family_id is not None and family_id in self._disclosed_family_ids:
            return True
        return test_hash is not None and test_hash in self._disclosed_test_hashes

    def validate_new_holdout_slice(
        self,
        candidates: Sequence[HoldoutCandidate | Mapping[str, Any]],
    ) -> HoldoutSliceValidationResult:
        """Reject any tuning-disclosed case OR any variant sharing a disclosed family (even paraphrased)."""
        accepted: list[str] = []
        rejected: list[HoldoutRejection] = []

        for item in candidates:
            if isinstance(item, HoldoutCandidate):
                cand = item
            else:
                cand = HoldoutCandidate(
                    case_id=str(item["case_id"]),
                    family_id=str(item["family_id"]),
                    test_hash=str(item["test_hash"]),
                    parent_case_id=str(item["parent_case_id"]) if item.get("parent_case_id") else None,
                )

            if cand.case_id in self._disclosed_case_ids:
                rejected.append(
                    HoldoutRejection(
                        case_id=cand.case_id,
                        family_id=cand.family_id,
                        reason="disclosed_case_id",
                    )
                )
            elif cand.test_hash in self._disclosed_test_hashes:
                rejected.append(
                    HoldoutRejection(
                        case_id=cand.case_id,
                        family_id=cand.family_id,
                        reason="disclosed_test_hash",
                    )
                )
            elif cand.family_id in self._disclosed_family_ids:
                rejected.append(
                    HoldoutRejection(
                        case_id=cand.case_id,
                        family_id=cand.family_id,
                        reason="disclosed_family_id",
                    )
                )
            elif cand.parent_case_id is not None and cand.parent_case_id in self._disclosed_case_ids:
                rejected.append(
                    HoldoutRejection(
                        case_id=cand.case_id,
                        family_id=cand.family_id,
                        reason="derived_from_disclosed_case",
                    )
                )
            else:
                accepted.append(cand.case_id)

        return HoldoutSliceValidationResult(
            ok=len(rejected) == 0,
            accepted_case_ids=tuple(sorted(accepted)),
            rejected=tuple(rejected),
        )


# ---------------------------------------------------------------------------
# 8. markdown-it-py Table/Link Parser & Multi-Channel Leak Scanner (07c, T08)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedMarkdownLink:
    """Single Markdown link extracted from ``markdown-it-py`` tokens."""

    label: str
    href: str
    title: str
    in_table: bool


@dataclass(frozen=True)
class ParsedMarkdownImage:
    """Single Markdown image extracted from ``markdown-it-py`` tokens."""

    alt: str
    src: str
    title: str


@dataclass(frozen=True)
class ParsedMarkdownTable:
    """Single Markdown table parsed via ``markdown-it-py`` (handles escaped ``\\|`` cleanly)."""

    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    row_dicts: tuple[dict[str, str], ...]
    row_links: tuple[dict[str, tuple[ParsedMarkdownLink, ...]], ...]


@dataclass(frozen=True)
class ParsedMarkdownDocument:
    """Structured view of tables, links, images, HTML, and reference definitions."""

    tables: tuple[ParsedMarkdownTable, ...]
    links: tuple[ParsedMarkdownLink, ...]
    images: tuple[ParsedMarkdownImage, ...]
    html_fragments: tuple[str, ...]
    reference_definitions: dict[str, dict[str, str]]
    text_fragments: tuple[str, ...]


def _extract_inline_parts(
    inline_token: Any,
    *,
    in_table: bool,
) -> tuple[str, list[ParsedMarkdownLink], list[ParsedMarkdownImage], list[str]]:
    children = inline_token.children or ()
    text_parts: list[str] = []
    links: list[ParsedMarkdownLink] = []
    images: list[ParsedMarkdownImage] = []
    html_frags: list[str] = []

    active_link: tuple[str, str, list[str]] | None = None
    for child in children:
        ctype = child.type
        if ctype == "link_open":
            href = str(child.attrGet("href") or "")
            title = str(child.attrGet("title") or "")
            active_link = (href, title, [])
        elif ctype == "link_close":
            if active_link is not None:
                href, title, lbl_parts = active_link
                links.append(
                    ParsedMarkdownLink(
                        label="".join(lbl_parts).strip(),
                        href=href,
                        title=title,
                        in_table=in_table,
                    )
                )
                active_link = None
        elif ctype == "image":
            src = str(child.attrGet("src") or "")
            title = str(child.attrGet("title") or "")
            alt_parts: list[str] = []
            if child.children:
                for sub in child.children:
                    if sub.content:
                        alt_parts.append(str(sub.content))
            alt = "".join(alt_parts) or str(child.content or "") or str(child.attrGet("alt") or "")
            images.append(ParsedMarkdownImage(alt=alt, src=src, title=title))
            if alt:
                text_parts.append(alt)
                if active_link is not None:
                    active_link[2].append(alt)
        elif ctype in ("text", "code_inline"):
            txt = str(child.content or "")
            text_parts.append(txt)
            if active_link is not None:
                active_link[2].append(txt)
        elif ctype in ("softbreak", "hardbreak"):
            text_parts.append(" ")
            if active_link is not None:
                active_link[2].append(" ")
        elif ctype == "html_inline":
            html_frags.append(str(child.content or ""))
        elif child.content:
            txt = str(child.content)
            text_parts.append(txt)
            if active_link is not None:
                active_link[2].append(txt)

    if not children and inline_token.content:
        text_parts.append(str(inline_token.content))

    return "".join(text_parts).strip(), links, images, html_frags


def parse_markdown_tables_and_links(text: str) -> ParsedMarkdownDocument:
    """Parse Markdown tables, links, images, HTML, and reference definitions via ``markdown-it-py``.

    Uses zero regex table parsing and handles escaped ``\\|`` inside table cells without false splits.
    """
    md = _get_markdown_it()
    env: dict[str, Any] = {}
    tokens = md.parse(text, env)

    tables: list[ParsedMarkdownTable] = []
    all_links: list[ParsedMarkdownLink] = []
    all_images: list[ParsedMarkdownImage] = []
    all_html: list[str] = []
    text_frags: list[str] = []

    in_table = False
    in_thead = False
    in_cell = False
    cur_headers: list[str] = []
    cur_rows: list[tuple[str, ...]] = []
    cur_row_links_list: list[list[tuple[ParsedMarkdownLink, ...]]] = []
    cur_row_cells: list[str] = []
    cur_row_cell_links: list[tuple[ParsedMarkdownLink, ...]] = []

    for tok in tokens:
        ttype = tok.type
        if ttype == "table_open":
            in_table = True
            cur_headers = []
            cur_rows = []
            cur_row_links_list = []
        elif ttype == "table_close":
            headers_t = tuple(cur_headers)
            row_dicts: list[dict[str, str]] = []
            row_link_dicts: list[dict[str, tuple[ParsedMarkdownLink, ...]]] = []
            for r_cells, r_links in zip(cur_rows, cur_row_links_list, strict=True):
                rd: dict[str, str] = {}
                rld: dict[str, tuple[ParsedMarkdownLink, ...]] = {}
                for idx_h, hdr in enumerate(headers_t):
                    rd[hdr] = r_cells[idx_h] if idx_h < len(r_cells) else ""
                    rld[hdr] = r_links[idx_h] if idx_h < len(r_links) else ()
                row_dicts.append(rd)
                row_link_dicts.append(rld)
            tables.append(
                ParsedMarkdownTable(
                    headers=headers_t,
                    rows=tuple(cur_rows),
                    row_dicts=tuple(row_dicts),
                    row_links=tuple(row_link_dicts),
                )
            )
            in_table = False
        elif ttype == "thead_open":
            in_thead = True
        elif ttype == "thead_close":
            in_thead = False
        elif ttype == "tr_open":
            cur_row_cells = []
            cur_row_cell_links = []
        elif ttype == "tr_close":
            if in_thead:
                cur_headers = list(cur_row_cells)
            else:
                cur_rows.append(tuple(cur_row_cells))
                cur_row_links_list.append(list(cur_row_cell_links))
        elif ttype in ("th_open", "td_open"):
            in_cell = True
        elif ttype in ("th_close", "td_close"):
            in_cell = False
        elif ttype == "inline":
            cell_txt, links, images, html_frags = _extract_inline_parts(tok, in_table=in_table and in_cell)
            all_links.extend(links)
            all_images.extend(images)
            all_html.extend(html_frags)
            if cell_txt:
                text_frags.append(cell_txt)
            if in_table and in_cell:
                cur_row_cells.append(cell_txt)
                cur_row_cell_links.append(tuple(links))
        elif ttype == "html_block":
            all_html.append(str(tok.content or ""))
        elif ttype in ("fence", "code_block") and tok.content:
            text_frags.append(str(tok.content))

    raw_refs = _as_mapping(env.get("references"))
    ref_defs: dict[str, dict[str, str]] = {}
    for rk, rv in raw_refs.items():
        if isinstance(rv, Mapping):
            ref_defs[str(rk)] = {
                "href": str(rv.get("href") or ""),
                "title": str(rv.get("title") or ""),
            }

    return ParsedMarkdownDocument(
        tables=tuple(tables),
        links=tuple(all_links),
        images=tuple(all_images),
        html_fragments=tuple(all_html),
        reference_definitions=ref_defs,
        text_fragments=tuple(text_frags),
    )


@dataclass(frozen=True)
class LeakFinding:
    """Single safe leak finding detected in a public Markdown file (never dumps secret payloads)."""

    channel: Literal[
        "raw_source",
        "reference_definition",
        "link_href",
        "link_title",
        "image_src",
        "image_caption",
        "html",
        "text",
    ]
    reason: str
    file_name: str | None = None


@dataclass(frozen=True)
class MarkdownLeakScanResult:
    """Multi-channel public Markdown leak scan result."""

    ok: bool
    findings: tuple[LeakFinding, ...]


def scan_public_markdown_for_leaks(
    markdown_text: str,
    *,
    forbidden_markers: Sequence[str] = (),
    forbidden_public_ips: Sequence[str] = (),
    raw_secrets: Sequence[str] = (),
    file_name: str | None = None,
) -> MarkdownLeakScanResult:
    """Scan public Markdown across text, links, images, HTML, reference definitions & raw source."""
    parsed = parse_markdown_tables_and_links(markdown_text)
    findings: list[LeakFinding] = []
    seen_pairs: set[tuple[str, str]] = set()

    norm_markers = tuple(m for m in forbidden_markers if isinstance(m, str) and m.strip())
    norm_ips = tuple(ip.strip() for ip in forbidden_public_ips if isinstance(ip, str) and ip.strip())

    def _record(
        channel: Literal[
            "raw_source",
            "reference_definition",
            "link_href",
            "link_title",
            "image_src",
            "image_caption",
            "html",
            "text",
        ],
        reason: str,
    ) -> None:
        key = (channel, reason)
        if key not in seen_pairs:
            seen_pairs.add(key)
            findings.append(LeakFinding(channel=channel, reason=reason, file_name=file_name))

    def _scan_text(
        channel: Literal[
            "raw_source",
            "reference_definition",
            "link_href",
            "link_title",
            "image_src",
            "image_caption",
            "html",
            "text",
        ],
        content: str,
    ) -> None:
        if not content:
            return
        if contains_secret_or_forbidden_material(content, raw_secrets=raw_secrets, check_ipv4=True):
            _record(channel, "secret_or_ipv4_detected")
        for pub_ip in norm_ips:
            if pub_ip in content:
                _record(channel, "forbidden_public_ip_detected")
        low = content.lower()
        for idx_m, marker in enumerate(norm_markers):
            if marker.lower() in low:
                _record(channel, f"forbidden_marker_{idx_m}_detected")

    for link in parsed.links:
        _scan_text("link_href", link.href)
        _scan_text("link_title", link.title)
        _scan_text("text", link.label)
    for img in parsed.images:
        _scan_text("image_src", img.src)
        _scan_text("image_caption", img.alt)
        _scan_text("image_caption", img.title)
    for html_frag in parsed.html_fragments:
        _scan_text("html", html_frag)
    for ref_val in parsed.reference_definitions.values():
        _scan_text("reference_definition", ref_val.get("href", ""))
        _scan_text("reference_definition", ref_val.get("title", ""))
    for txt in parsed.text_fragments:
        _scan_text("text", txt)
    # Raw source scan catches unused reference definitions, comments, raw URLs, etc.
    _scan_text("raw_source", markdown_text)

    return MarkdownLeakScanResult(ok=len(findings) == 0, findings=tuple(findings))


# ---------------------------------------------------------------------------
# 9. Deterministic Jinja2 (StrictUndefined) Renderer & Explicit-Null Guard (07a, 07.7)
# ---------------------------------------------------------------------------


def _md_cell_filter(value: Any) -> str:
    text = str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")
    # Escape unescaped pipes without double-escaping already-escaped \|
    return re.sub(r"(?<!\\)\|", r"\\|", text)


def _md_link_label_filter(value: Any) -> str:
    text = _md_cell_filter(value)
    return text.replace("[", r"\[").replace("]", r"\]")


def _md_block_filter(value: Any) -> str:
    return str(value).strip()


def _require_null_reason_filter(reason: Any) -> str:
    if not isinstance(reason, str) or not reason.strip():
        raise ExplicitNullWithoutReasonError(
            "Explicit None metric or nullable field rendered without a non-empty reason."
        )
    return reason.strip()


def _build_jinja_env() -> Environment:
    env = Environment(
        loader=PackageLoader("stackhand.observability", "templates"),
        undefined=StrictUndefined,
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["md_cell"] = _md_cell_filter
    env.filters["md_link_label"] = _md_link_label_filter
    env.filters["md_block"] = _md_block_filter
    env.filters["require_null_reason"] = _require_null_reason_filter
    return env


def validate_explicit_nulls_have_reasons(obj: Any, *, path: str = "$") -> None:
    """Recursively enforce that every explicit ``None`` metric/measured field has a non-empty reason."""
    if isinstance(obj, Mapping):
        for field_key, reason_keys in _NULLABLE_VALUE_REASON_PAIRS.items():
            if field_key in obj and obj[field_key] is None:
                has_reason = any(isinstance(obj.get(rk), str) and bool(obj[rk].strip()) for rk in reason_keys)
                if not has_reason:
                    raise ExplicitNullWithoutReasonError(
                        f"Explicit None at {path}.{field_key} requires a non-empty reason in {reason_keys}."
                    )
        for k, v in obj.items():
            validate_explicit_nulls_have_reasons(v, path=f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            validate_explicit_nulls_have_reasons(item, path=f"{path}[{idx}]")


def render_o07_template(template_name: str, context: Mapping[str, Any]) -> str:
    """Validate explicit nulls and render one O-07 Jinja2 template under ``StrictUndefined``."""
    validate_explicit_nulls_have_reasons(context)
    env = _build_jinja_env()
    template = env.get_template(template_name)
    return str(template.render(**dict(context)))


def _redact_auth_header(match: re.Match[str]) -> str:
    token = match.group(1)
    stripped = token.rstrip(".,;)\"'`]}")
    if not stripped:
        return "[redacted]"
    suffix = token[len(stripped) :]
    return f"[redacted]{suffix}"


def _redact_standalone_auth_scheme(text: str, pattern: re.Pattern[str]) -> str:
    parts: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        start = match.start()
        if start < cursor:
            continue
        raw_token = match.group(2)
        token = raw_token.rstrip(".")
        if not token:
            continue
        if token.isalpha() and (token.islower() or token.istitle()):
            continue
        full_end = match.end() + len(match.group(1)) + len(raw_token)
        trailing_dots = raw_token[len(token) :]
        parts.append(text[cursor:start])
        parts.append("[redacted]")
        parts.append(trailing_dots)
        cursor = full_end
    if not parts:
        return text
    parts.append(text[cursor:])
    return "".join(parts)


def sanitize_public_prose_for_markdown(text: str) -> str:
    """Deterministically redact accidental IPv4/IPv6 literals and secret patterns in public prose.

    Applied strictly to untrusted free-text prose (judge basis, summaries, excerpts, postmortem
    descriptions, open gaps, commentary) BEFORE Jinja2 rendering into public O-07 Markdown:
    - PEM private key blocks and markers -> ``[redacted]``
    - SSH public key blobs -> ``[redacted]``
    - Explicit ``Authorization: Bearer/Basic ...`` headers and standalone secret ``Bearer``/``Basic``
      tokens (preserving ordinary prose such as ``"basic checks"``) -> ``[redacted]``
    - IPv4 dotted quads (matching ``safe_log._IPV4_RE``) and standalone IPv6 literals -> ``[ip-redacted]``

    Preserves 3-part versions (``8.3.24``, ``22.04.4``, ``0.40.21``), floats (``28.9``),
    timestamps, technical IDs, hashes, and caller-defined holdout markers (which MUST still be
    caught by ``scan_public_markdown_for_leaks``).
    """
    if not text:
        return text
    out = _PEM_BLOCK_RE.sub("[redacted]", text)
    out = _PEM_TRUNCATED_RE.sub("[redacted]", out)
    out = _PEM_OR_OPENSSH_RE.sub("[redacted]", out)
    out = _SSH_PUBLIC_KEY_SANITIZE_RE.sub("[redacted]", out)
    out = _AUTH_HEADER_SANITIZE_RE.sub(_redact_auth_header, out)
    out = _redact_standalone_auth_scheme(out, _BEARER_SANITIZE_RE)
    out = _redact_standalone_auth_scheme(out, _BASIC_SANITIZE_RE)
    out = _IPV4_SANITIZE_RE.sub("[ip-redacted]", out)

    stripped = out.strip()
    if ":" in stripped:
        candidate = stripped
        wrapped_backticks = len(stripped) >= 2 and stripped[0] == "`" and stripped[-1] == "`"
        if wrapped_backticks:
            candidate = stripped[1:-1].strip()
        if ":" in candidate:
            try:
                ipaddress.ip_address(candidate)
            except ValueError:
                pass
            else:
                return "`[ip-redacted]`" if wrapped_backticks else "[ip-redacted]"
    return out


def _sanitize_opt_prose(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return sanitize_public_prose_for_markdown(value)
    return sanitize_public_prose_for_markdown(str(value))


def _sanitize_public_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return sanitize_public_prose_for_markdown(value)
    return sanitize_public_prose_for_markdown(str(value))


def render_incident_postmortem_markdown(incident: IncidentPostmortem) -> str:
    """Render a Google SRE ``IncidentPostmortem`` to deterministic Markdown via Jinja2."""
    context = {
        "incident": {
            "incident_id": incident.incident_id,
            "title": sanitize_public_prose_for_markdown(incident.title),
            "signal": sanitize_public_prose_for_markdown(incident.signal),
            "env": incident.env,
            "owner": sanitize_public_prose_for_markdown(incident.owner),
            "is_training_drill": incident.is_training_drill,
            "client_local_only": incident.client_local_only,
            "excluded_from_eval_shares": incident.excluded_from_eval_shares,
            "period_start_utc": incident.period_start_utc,
            "period_end_utc": incident.period_end_utc,
            "detection": sanitize_public_prose_for_markdown(incident.detection),
            "impact": {
                "window_start_utc": incident.impact.window_start_utc,
                "window_end_utc": incident.impact.window_end_utc,
                "confirmed_minimum_affected": incident.impact.confirmed_minimum_affected,
                "affected_request_ids": list(incident.impact.affected_request_ids),
                "affected_scope_ids": list(incident.impact.affected_scope_ids),
                "unclosed_session_ids": list(incident.impact.unclosed_session_ids),
                "unknown_gap_count": incident.impact.unknown_gap_count,
                "unknown_gap_reason": _sanitize_opt_prose(incident.impact.unknown_gap_reason),
                "lost_outcome_fabricated": incident.impact.lost_outcome_fabricated,
            },
            "timeline": [
                {
                    "ts_utc": t.ts_utc,
                    "source": t.source,
                    "step": t.step,
                    "request_id": t.request_id,
                    "trace_id": t.trace_id,
                    "scope_label": t.scope_label,
                    "event_id": t.event_id,
                    "seq": t.seq,
                    "summary": sanitize_public_prose_for_markdown(t.summary),
                }
                for t in incident.timeline
            ],
            "root_cause_status": incident.root_cause_status,
            "root_cause_summary": sanitize_public_prose_for_markdown(incident.root_cause_summary),
            "mitigation_steps": [sanitize_public_prose_for_markdown(s) for s in incident.mitigation_steps],
            "recovery_check": {
                "performed": incident.recovery_check.performed,
                "write_succeeded": incident.recovery_check.write_succeeded,
                "control_request_id": incident.recovery_check.control_request_id,
                "persisted_event_id": incident.recovery_check.persisted_event_id,
                "persisted_seq": incident.recovery_check.persisted_seq,
                "verified_at_utc": incident.recovery_check.verified_at_utc,
            },
            "recovery_confirmed": incident.recovery_confirmed,
            "recovery_unconfirmed_reason": _sanitize_opt_prose(incident.recovery_unconfirmed_reason),
            "prevention_actions": [
                sanitize_public_prose_for_markdown(a) for a in incident.prevention_actions
            ],
            "related_defect_case_ids": list(incident.related_defect_case_ids),
            "open_gaps": [sanitize_public_prose_for_markdown(g) for g in incident.open_gaps],
        }
    }
    return render_o07_template("incident_postmortem.md.j2", context)


def _case_doc_to_template_dict(doc: FailureCaseDocument, *, href_prefix: str = "") -> dict[str, Any]:
    return {
        "case_id": doc.case_id,
        "dataset": doc.unit_key.dataset,
        "split": doc.unit_key.split,
        "cycle_id": doc.unit_key.cycle_id,
        "test_id": doc.unit_key.test_id,
        "test_hash": doc.unit_key.test_hash,
        "variant": doc.unit_key.variant,
        "repeat": doc.unit_key.repeat,
        "seed": doc.unit_key.seed,
        "bucket": doc.bucket,
        "status": doc.status,
        "overall_task_outcome": doc.overall_task_outcome,
        "state_status": doc.state_status,
        "text_eval_status": doc.text_eval_status,
        "composite_e2e_status": doc.composite_e2e_status,
        "first_divergence": _sanitize_opt_prose(doc.first_divergence),
        "first_divergence_tact": doc.first_divergence_tact,
        "judge_invoked_for_absent_reply": doc.judge_invoked_for_absent_reply,
        "build_version": doc.build_version,
        "expected_branch": _sanitize_opt_prose(doc.expected_branch),
        "user_impact": _sanitize_opt_prose(doc.user_impact),
        "proven_mechanism": _sanitize_opt_prose(doc.proven_mechanism),
        "open_hypotheses": [sanitize_public_prose_for_markdown(h) for h in doc.open_hypotheses],
        "gaps": [sanitize_public_prose_for_markdown(g) for g in doc.gaps],
        "cross_references": [sanitize_public_prose_for_markdown(c) for c in doc.cross_references],
        "owner": _sanitize_opt_prose(doc.owner),
        "proposed_fix": _sanitize_opt_prose(doc.proposed_fix),
        "regression_test": _sanitize_opt_prose(doc.regression_test),
        "replay_status": _sanitize_opt_prose(doc.replay_status),
        "node_isolate_comparison": _sanitize_opt_prose(doc.node_isolate_comparison),
        "fact_count": len(doc.facts),
        "fact_summary": "; ".join(f"{f.fact_key.metric}:{f.status}" for f in doc.facts),
        "href": f"{href_prefix}{doc.case_id}.md",
        "facts": [
            {
                "fact_id": f.fact_id,
                "metric": f.fact_key.metric,
                "slice_kind": f.fact_key.slice_kind,
                "tact": f.fact_key.tact,
                "criterion_number": f.fact_key.criterion_number,
                "scope_kind": f.fact_key.scope_kind,
                "scope_id": f.fact_key.scope_id,
                "model_call_id": f.fact_key.model_call_id,
                "check_flag": f.fact_key.check_flag,
                "model_kind": f.fact_key.model_kind,
                "status": f.status,
                "classification": f.classification,
                "summary": sanitize_public_prose_for_markdown(f.summary),
                "expected_branch": _sanitize_opt_prose(f.expected_branch),
                "expected_value": _sanitize_opt_prose(f.expected_value),
                "actual_value": _sanitize_opt_prose(f.actual_value),
                "unit": f.unit,
                "criterion_ref": f.criterion_ref,
                "judge_basis": _sanitize_opt_prose(f.judge_basis),
                "manual_verification_status": f.manual_verification_status,
                "first_divergence": _sanitize_opt_prose(f.first_divergence),
                "gap_reason": _sanitize_opt_prose(f.gap_reason),
                "evidence": [
                    {
                        "event_id": ev.event_id,
                        "scope_label": ev.scope_label,
                        "seq": ev.seq,
                        "trace_id": ev.trace_id,
                        "span_id": ev.span_id,
                        "role": ev.role,
                        "tact": ev.tact,
                        "field_path": ev.field_path,
                        "expected_value": _sanitize_public_value(ev.expected_value),
                        "actual_value": _sanitize_public_value(ev.actual_value),
                        "unit": ev.unit,
                        "excerpt": _sanitize_opt_prose(ev.excerpt),
                        "slice_label": ev.slice_label,
                        "bundle_ref": ev.bundle_ref,
                        "bundle_sha256": ev.bundle_sha256,
                        "correlation_gap": _sanitize_opt_prose(ev.correlation_gap),
                    }
                    for ev in f.evidence
                ],
            }
            for f in doc.facts
        ],
    }


def _pct_label(val: float | None) -> str | None:
    if val is None:
        return None
    return f"{val * 100.0:.2f}%"


def _extract_cost_bucket_row(level: str, scope: str, bucket: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize both nested E-F14 ``cost_and_latency`` buckets and flat legacy buckets without substituting lower bounds."""
    tokens_blk = bucket.get("tokens") if isinstance(bucket.get("tokens"), Mapping) else None
    dur_blk = bucket.get("duration") if isinstance(bucket.get("duration"), Mapping) else None
    gpu_blk = bucket.get("gpu") if isinstance(bucket.get("gpu"), Mapping) else None

    if bucket.get("model_calls") is not None:
        model_calls = int(bucket["model_calls"])
    elif bucket.get("physical_model_attempts") is not None:
        model_calls = int(bucket["physical_model_attempts"])
    elif bucket.get("physical_sends") is not None:
        model_calls = int(bucket["physical_sends"])
    elif bucket.get("logical_requests") is not None:
        model_calls = int(bucket["logical_requests"])
    else:
        model_calls = 0

    if tokens_blk is not None:
        in_tok = tokens_blk.get("total_input_tokens")
        out_tok = tokens_blk.get("total_output_tokens")
        usage_cov = (
            tokens_blk.get("usage_coverage") if isinstance(tokens_blk.get("usage_coverage"), Mapping) else {}
        )
        cov_lbl = usage_cov.get("label")
        tok_miss = (
            f"incomplete_usage_coverage:{cov_lbl}" if isinstance(cov_lbl, str) and cov_lbl else "not_recorded"
        )
        in_tok_reason = bucket.get("input_tokens_reason") or (tok_miss if in_tok is None else None)
        out_tok_reason = bucket.get("output_tokens_reason") or (tok_miss if out_tok is None else None)
    else:
        in_tok = bucket.get("input_tokens")
        out_tok = bucket.get("output_tokens")
        in_tok_reason = bucket.get("input_tokens_reason") or ("not_recorded" if in_tok is None else None)
        out_tok_reason = bucket.get("output_tokens_reason") or ("not_recorded" if out_tok is None else None)

    if dur_blk is not None:
        elapsed_s = dur_blk.get("confirmed_client_elapsed_s")
    else:
        elapsed_s = bucket.get("elapsed_s")
    elapsed_s_reason = bucket.get("elapsed_s_reason") or ("not_recorded" if elapsed_s is None else None)

    if gpu_blk is not None:
        inc_reasons = [str(r) for r in (gpu_blk.get("incomplete_reasons") or ()) if str(r).strip()]
        inc_label = "; ".join(inc_reasons) if inc_reasons else None
        # Strict GPU honesty: NEVER substitute measured_cost_usd lower bound when total_cost_usd is None!
        total_gpu_h = gpu_blk.get("total_gpu_hours")
        if total_gpu_h is not None and not isinstance(total_gpu_h, bool):
            gpu_s: float | None = float(total_gpu_h) * 3600.0
        else:
            gpu_s = None
        cost_usd: float | None = (
            float(gpu_blk["total_cost_usd"])
            if (
                gpu_blk.get("total_cost_usd") is not None
                and not isinstance(gpu_blk.get("total_cost_usd"), bool)
            )
            else None
        )
        gpu_time_s_reason = bucket.get("gpu_time_s_reason") or (
            inc_label or "gpu_time_unmeasured" if gpu_s is None else None
        )
        cost_usd_reason = bucket.get("cost_usd_reason") or (
            inc_label or "gpu_cost_unmeasured" if cost_usd is None else None
        )
    else:
        gpu_s = (
            bucket.get("measured_gpu_seconds")
            if "measured_gpu_seconds" in bucket
            else bucket.get("gpu_time_s")
        )
        cost_usd = (
            bucket.get("measured_cost_usd") if "measured_cost_usd" in bucket else bucket.get("cost_usd")
        )
        gpu_time_s_reason = bucket.get("gpu_time_s_reason") or (
            "gpu_time_unmeasured" if gpu_s is None else None
        )
        cost_usd_reason = bucket.get("cost_usd_reason") or (
            "gpu_cost_unmeasured" if cost_usd is None else None
        )

    return {
        "level": level,
        "scope": scope,
        "model_calls": model_calls,
        "judge_calls": int(bucket.get("judge_calls") or 0),
        "input_tokens": in_tok,
        "input_tokens_reason": _sanitize_opt_prose(in_tok_reason),
        "output_tokens": out_tok,
        "output_tokens_reason": _sanitize_opt_prose(out_tok_reason),
        "elapsed_s": elapsed_s,
        "elapsed_s_reason": _sanitize_opt_prose(elapsed_s_reason),
        "gpu_time_s": gpu_s,
        "gpu_time_s_reason": _sanitize_opt_prose(gpu_time_s_reason),
        "cost_usd": cost_usd,
        "cost_usd_reason": _sanitize_opt_prose(cost_usd_reason),
    }


def _build_design_context(
    *,
    manifest: Mapping[str, Any],
    summary: Mapping[str, Any],
    inventory: FailureInventory,
    r1_audit: R1ManualAuditReport,
    public_holdout_rows: Sequence[Mapping[str, str]],
    author_commentary: str,
    metric_proposals: Sequence[Mapping[str, Any]] = (),
    incidents: Sequence[IncidentPostmortem] = (),
) -> dict[str, Any]:
    # Pair-weight metrics: primary_metrics + e2e_metrics + format_metrics
    pair_rows: list[dict[str, Any]] = []
    for section_key in ("primary_metrics", "e2e_metrics"):
        sec = _as_mapping(summary.get(section_key))
        for mname in sorted(sec.keys()):
            row = sec[mname]
            if not isinstance(row, Mapping):
                continue
            thresh = _PRIMARY_THRESHOLDS_FALLBACK.get(mname, {})
            target = row.get("target") if "target" in row else thresh.get("target")
            alert = row.get("absolute_alert") if "absolute_alert" in row else thresh.get("absolute_alert")
            val = row.get("value")
            sig_kinds = sorted(
                {
                    str(s.get("kind"))
                    for s in (row.get("signals") or ())
                    if isinstance(s, Mapping) and s.get("kind")
                }
            )
            if (
                val is not None
                and alert is not None
                and val < alert
                and "below_section_3_1_threshold" not in sig_kinds
            ):
                sig_kinds.append("below_section_3_1_threshold")
            if val is None:
                goal_label = "incomplete"
            elif target is None:
                goal_label = "no_target"
            else:
                goal_label = "yes" if val >= target else "no"
            pair_rows.append(
                {
                    "metric": str(mname),
                    "unit": str(row.get("unit") or "leaf_repeat"),
                    "numerator": row.get("numerator"),
                    "denominator": row.get("denominator"),
                    "value": val,
                    "reason": _sanitize_opt_prose(row.get("reason")),
                    "target_label": _pct_label(target),
                    "alert_label": _pct_label(alert),
                    "goal_attained_label": goal_label,
                    "alert_flags_label": ", ".join(sig_kinds) if sig_kinds else "none",
                }
            )

    fmt_sec = _as_mapping(summary.get("format_metrics"))
    for fm_key in ("fmt-json", "fmt-schema"):
        frow = fmt_sec.get(fm_key)
        if not isinstance(frow, Mapping):
            continue
        thresh = _PRIMARY_THRESHOLDS_FALLBACK.get(fm_key, {})
        target = frow.get("target") if "target" in frow else thresh.get("target")
        alert = frow.get("absolute_alert") if "absolute_alert" in frow else thresh.get("absolute_alert")
        val = frow.get("value")
        sig_kinds = sorted(
            {
                str(s.get("kind"))
                for s in (frow.get("signals") or ())
                if isinstance(s, Mapping) and s.get("kind")
            }
        )
        if (
            val is not None
            and alert is not None
            and val < alert
            and "below_section_3_1_threshold" not in sig_kinds
        ):
            sig_kinds.append("below_section_3_1_threshold")
        goal_label = (
            "incomplete" if val is None else ("yes" if (target is not None and val >= target) else "no")
        )
        pair_rows.append(
            {
                "metric": fm_key,
                "unit": str(frow.get("unit") or "logical_model_turn"),
                "numerator": frow.get("numerator"),
                "denominator": frow.get("denominator"),
                "value": val,
                "reason": _sanitize_opt_prose(frow.get("reason")),
                "target_label": _pct_label(target),
                "alert_label": _pct_label(alert),
                "goal_attained_label": goal_label,
                "alert_flags_label": ", ".join(sig_kinds) if sig_kinds else "none",
            }
        )
    pair_rows.sort(key=lambda r: r["metric"])

    # Equal-weight metrics & cross-repeat variance / flips
    eq_sec = _as_mapping(summary.get("equal_weight_metrics"))
    equal_weight_rows: list[dict[str, Any]] = []
    variance_rows: list[dict[str, Any]] = []
    for mname in sorted(eq_sec.keys()):
        erow = eq_sec[mname]
        if not isinstance(erow, Mapping):
            continue
        sig_kinds = sorted(
            {
                str(s.get("kind"))
                for s in (erow.get("signals") or ())
                if isinstance(s, Mapping) and s.get("kind")
            }
        )
        conf_val = erow.get("confirmed_value")
        equal_weight_rows.append(
            {
                "metric": str(mname),
                "unit": str(erow.get("unit") or "test_equal_weight"),
                "complete_tests": int(erow.get("complete_tests") or 0),
                "applicable_tests": erow.get("applicable_tests"),
                "value": erow.get("value"),
                "reason": _sanitize_opt_prose(erow.get("reason")),
                "confirmed_value": conf_val,
                "confirmed_reason": _sanitize_opt_prose(erow.get("reason") or "no_completed_tests")
                if conf_val is None
                else None,
                "target_label": _pct_label(erow.get("target")),
                "alert_label": _pct_label(erow.get("absolute_alert")),
                "alert_flags_label": ", ".join(sig_kinds) if sig_kinds else "none",
            }
        )
        for trow in sorted(erow.get("by_test") or (), key=lambda x: str(x.get("test_id") or "")):
            if not isinstance(trow, Mapping):
                continue
            rep_outcomes = _as_mapping(trow.get("repeat_outcomes"))
            distinct_concrete = {v for v in rep_outcomes.values() if v in ("pass", "fail")}
            flipped = len(distinct_concrete) > 1
            rep_label = ", ".join(
                f"r{rk}={rep_outcomes[rk]}"
                for rk in sorted(rep_outcomes.keys(), key=lambda x: int(x) if str(x).isdigit() else str(x))
            )
            tp_rate = trow.get("test_pass_rate")
            variance_rows.append(
                {
                    "metric": str(mname),
                    "test_id": str(trow.get("test_id") or ""),
                    "planned_repeats": int(trow.get("planned_repeats") or 0),
                    "passed_repeats": int(trow.get("passed_repeats") or 0),
                    "failed_repeats": int(trow.get("failed_repeats") or 0),
                    "incomplete_repeats": int(trow.get("incomplete_repeats") or 0),
                    "test_pass_rate": tp_rate,
                    "pass_rate_reason": "incomplete_repeats" if tp_rate is None else None,
                    "flipped": flipped,
                    "repeat_outcomes_label": rep_label or "none",
                }
            )

    # Signals
    signals_out: list[dict[str, Any]] = []
    for sig in summary.get("signals") or ():
        if not isinstance(sig, Mapping):
            continue
        signals_out.append(
            {
                "kind": str(sig.get("kind") or "signal"),
                "metric": str(sig.get("metric") or ""),
                "value": sig.get("value"),
                "reason": _sanitize_opt_prose(sig.get("reason")),
                "threshold": sig.get("threshold"),
                "threshold_reason": _sanitize_opt_prose(sig.get("threshold_reason")),
                "auto_rollback": bool(sig.get("auto_rollback", False)),
            }
        )
    signals_out.sort(key=lambda s: (s["kind"], s["metric"]))

    # Cost, time, tokens, GPU-time, judge calls (cycle / pass / test)
    cost_sec = _as_mapping(summary.get("cost_and_latency"))
    cost_rows: list[dict[str, Any]] = []

    def _append_cost_bucket(level: str, scope: str, bucket: Mapping[str, Any]) -> None:
        cost_rows.append(_extract_cost_bucket_row(level, scope, bucket))

    cycle_bucket = cost_sec.get("cycle")
    if isinstance(cycle_bucket, Mapping):
        _append_cost_bucket(
            "cycle", str(summary.get("run_id") or manifest.get("run_id") or "cycle"), cycle_bucket
        )
    by_pass = _as_mapping(cost_sec.get("by_pass"))
    for p_key in sorted(by_pass.keys(), key=lambda x: int(x) if str(x).isdigit() else str(x)):
        if isinstance(by_pass[p_key], Mapping):
            _append_cost_bucket("pass", f"R{p_key}", by_pass[p_key])
    by_test = _as_mapping(cost_sec.get("by_test"))
    for t_key in sorted(by_test.keys()):
        if isinstance(by_test[t_key], Mapping):
            _append_cost_bucket("test", str(t_key), by_test[t_key])

    # Diagnostic metrics + metric proposals
    diag_rows: list[dict[str, Any]] = []
    diag_sec = _as_mapping(summary.get("diagnostic_metrics"))
    for dname in sorted(diag_sec.keys()):
        drow = diag_sec[dname]
        if isinstance(drow, Mapping):
            diag_rows.append(
                {
                    "metric": str(dname),
                    "unit": str(drow.get("unit") or "leaf_repeat"),
                    "numerator": drow.get("numerator"),
                    "denominator": drow.get("denominator"),
                    "value": drow.get("value"),
                    "reason": _sanitize_opt_prose(drow.get("reason")),
                }
            )
    for prop in sorted(metric_proposals, key=lambda p: str(p.get("metric") or "")):
        diag_rows.append(
            {
                "metric": f"[proposal] {prop.get('metric', '')}",
                "unit": str(prop.get("unit") or "proposal"),
                "numerator": prop.get("numerator"),
                "denominator": prop.get("denominator"),
                "value": prop.get("value"),
                "reason": _sanitize_opt_prose(prop.get("reason")),
            }
        )

    # Coverage
    raw_cov = _as_mapping(summary.get("coverage"))
    exec_reps = raw_cov.get("executed_repeats") or []
    coverage_ctx = {
        "repeat_schedule": raw_cov.get("repeat_schedule") or manifest.get("repeat_schedule"),
        "repeat_schedule_hash": raw_cov.get("repeat_schedule_hash") or manifest.get("repeat_schedule_hash"),
        "coverage_status": str(raw_cov.get("coverage_status") or "partial"),
        "planned_units_total": int(raw_cov.get("planned_units_total") or 0),
        "scheduled_completed_units": int(raw_cov.get("scheduled_completed_units") or 0),
        "extra_unscheduled_units": int(raw_cov.get("extra_unscheduled_units") or 0),
        "pending_judge_units": int(raw_cov.get("pending_judge_units") or 0),
        "executed_repeats_label": ", ".join(str(r) for r in exec_reps) if exec_reps else "none",
    }

    # System outcomes & blocking gate verdict
    sys_sec = _as_mapping(summary.get("system"))
    sys_failed = int(sys_sec.get("failed") or 0)
    sys_incomplete = int(sys_sec.get("incomplete") or 0)
    release_blocked = bool(sys_sec.get("release_blocked", sys_failed > 0))
    release_incomplete = bool(sys_sec.get("release_incomplete", sys_incomplete > 0))
    if release_blocked:
        gate_verdict = "BLOCKED_BY_SYSTEM_FAILURE (blocks release regardless of model quality)"
    elif release_incomplete or not r1_audit.complete:
        gate_verdict = "OPEN_INCOMPLETE (pending system checks or R1 manual verification)"
    else:
        gate_verdict = "ELIGIBLE_FOR_HUMAN_DECISION"

    system_ctx = {
        "total": int(sys_sec.get("total") or 0),
        "passed": int(sys_sec.get("passed") or 0),
        "failed": sys_failed,
        "incomplete": sys_incomplete,
        "release_blocked": release_blocked,
        "release_incomplete": release_incomplete,
    }

    # Manifest summary
    model_info = _as_mapping(manifest.get("model"))
    judge_info = _as_mapping(manifest.get("judge"))
    manifest_ctx = {
        "run_id": str(summary.get("run_id") or manifest.get("run_id") or inventory.cycle_id),
        "methodology_version": str(
            summary.get("methodology_version") or manifest.get("methodology_version") or "0.5"
        ),
        "dataset_version": str(summary.get("dataset_version") or manifest.get("dataset_version") or "0.5"),
        "dataset_hash": summary.get("dataset_hash") or manifest.get("dataset_hash"),
        "model_name": (
            model_info.get("model_name")
            or model_info.get("model_tag")
            or model_info.get("candidate_id")
            or model_info.get("name")
            or manifest.get("candidate_profile")
            or manifest.get("model_name")
        ),
        "model_digest": (
            model_info.get("model_digest")
            or model_info.get("runtime_tag_digest")
            or manifest.get("model_digest")
            or manifest.get("runtime_tag_digest")
        ),
        "judge_model": judge_info.get("model") or manifest.get("judge_model"),
    }

    # Decision
    raw_dec = _as_mapping(summary.get("decision"))
    decision_ctx = {
        "status": str(raw_dec.get("status") or "pending"),
        "decided_by": _sanitize_opt_prose(raw_dec.get("decided_by")),
        "decided_at": raw_dec.get("decided_at"),
        "rationale": _sanitize_opt_prose(raw_dec.get("rationale")),
    }

    open_docs = [d for d in inventory.documents if d.bucket != "closed_holdout"]
    proven_mechanisms = sorted(
        {sanitize_public_prose_for_markdown(d.proven_mechanism) for d in open_docs if d.proven_mechanism}
    )
    open_hypotheses = sorted(
        {sanitize_public_prose_for_markdown(h) for d in open_docs for h in d.open_hypotheses}
    )

    return {
        "manifest": manifest_ctx,
        "historical_mr1e_policy": HISTORICAL_MR1E_NOTE,
        "coverage": coverage_ctx,
        "pair_weight_rows": pair_rows,
        "equal_weight_rows": equal_weight_rows,
        "variance_rows": variance_rows,
        "signals": signals_out,
        "r1_audit": {
            "expected_total": r1_audit.expected_total,
            "verified_unique": r1_audit.verified_unique,
            "coverage_fraction": r1_audit.coverage_fraction,
            "verified_agree": r1_audit.verified_agree,
            "verified_disagree": r1_audit.verified_disagree,
            "pending_unique": r1_audit.pending_unique,
            "duplicate_keys": list(r1_audit.duplicate_keys),
            "complete": r1_audit.complete,
        },
        "r1_acceptance_status": "CLOSED_COMPLETE" if r1_audit.complete else "OPEN_INCOMPLETE",
        "system_summary": system_ctx,
        "release_gate_verdict": gate_verdict,
        "cost_rows": cost_rows,
        "diagnostic_rows": diag_rows,
        "decision": decision_ctx,
        "author_commentary": sanitize_public_prose_for_markdown(author_commentary),
        "open_case_rows": [_case_doc_to_template_dict(d, href_prefix="failures/") for d in open_docs],
        "closed_holdout_rows": sorted(
            [{"public_id": str(r["public_id"]), "outcome": str(r["outcome"])} for r in public_holdout_rows],
            key=lambda r: (r["public_id"], r["outcome"]),
        ),
        "proven_mechanisms": proven_mechanisms,
        "open_hypotheses": open_hypotheses,
        "open_gaps": [
            {
                "gap_id": g.gap_id,
                "kind": g.kind,
                "reason": sanitize_public_prose_for_markdown(g.reason),
                "owner": sanitize_public_prose_for_markdown(g.owner),
                "remediation": sanitize_public_prose_for_markdown(g.remediation),
            }
            for g in inventory.open_gaps
        ],
        "incident_rows": [
            {
                "incident_id": inc.incident_id,
                "env": inc.env,
                "title": sanitize_public_prose_for_markdown(inc.title),
                "recovery_confirmed": inc.recovery_confirmed,
                "href": f"incidents/{inc.incident_id}.md",
            }
            for inc in sorted(incidents, key=lambda i: i.incident_id)
        ],
    }


@dataclass(frozen=True)
class RenderedO07Bundle:
    """Deterministic rendered O-07 artifact bundle on disk."""

    output_dir: Path
    index_path: Path
    case_paths: dict[str, Path]
    design_path: Path
    incident_paths: dict[str, Path]
    file_sha256: dict[str, str]


def render_o07_bundle(
    *,
    output_dir: Path | str,
    manifest: Mapping[str, Any],
    summary: Mapping[str, Any],
    inventory: FailureInventory,
    r1_audit: R1ManualAuditReport,
    public_holdout_rows: Sequence[Mapping[str, str]] = (),
    incidents: Sequence[IncidentPostmortem] = (),
    author_commentary: str = "_Author commentary pending human review._",
    metric_proposals: Sequence[Mapping[str, Any]] = (),
    build_version: str | None = None,
    enforce_leak_check: bool = True,
    forbidden_markers: Sequence[str] = (),
    forbidden_public_ips: Sequence[str] = (),
    raw_secrets: Sequence[str] = (),
) -> RenderedO07Bundle:
    """Deterministically render ``failures/index.md``, ``failures/<case_id>.md``, and ``design_9_4_9_5.md``."""
    out_root = Path(output_dir)
    failures_dir = out_root / "failures"
    failures_dir.mkdir(parents=True, exist_ok=True)

    open_docs = [d for d in inventory.documents if d.bucket != "closed_holdout"]
    main_cases = [_case_doc_to_template_dict(d) for d in open_docs if d.bucket == "main"]
    system_cases = [_case_doc_to_template_dict(d) for d in open_docs if d.bucket == "system"]
    extra_cases = [_case_doc_to_template_dict(d) for d in open_docs if d.bucket == "extra"]

    sorted_holdout_rows = sorted(
        [{"public_id": str(r["public_id"]), "outcome": str(r["outcome"])} for r in public_holdout_rows],
        key=lambda r: (r["public_id"], r["outcome"]),
    )

    confirmed_cnt = sum(1 for d in open_docs if d.status in ("fail", "pass_with_format_error"))
    index_ctx = {
        "cycle_id": inventory.cycle_id,
        "dataset": inventory.dataset,
        "build_version": build_version or manifest.get("build_version"),
        "documented_count": len(open_docs),
        "required_count": len(open_docs),
        "confirmed_count": confirmed_cnt,
        "historical_example_note": HISTORICAL_MR1E_NOTE,
        "main_cases": main_cases,
        "closed_holdout_rows": sorted_holdout_rows,
        "system_cases": system_cases,
        "extra_cases": extra_cases,
        "open_gaps": [
            {
                "gap_id": g.gap_id,
                "kind": g.kind,
                "reason": sanitize_public_prose_for_markdown(g.reason),
                "owner": sanitize_public_prose_for_markdown(g.owner),
                "remediation": sanitize_public_prose_for_markdown(g.remediation),
            }
            for g in inventory.open_gaps
        ],
        "incident_rows": [
            {
                "incident_id": inc.incident_id,
                "env": inc.env,
                "title": sanitize_public_prose_for_markdown(inc.title),
                "recovery_confirmed": inc.recovery_confirmed,
                "href": f"../incidents/{inc.incident_id}.md",
            }
            for inc in sorted(incidents, key=lambda i: i.incident_id)
        ],
    }

    rendered_files: dict[Path, str] = {}
    index_path = failures_dir / "index.md"
    rendered_files[index_path] = render_o07_template("failures_index.md.j2", index_ctx)

    case_paths: dict[str, Path] = {}
    for doc in open_docs:
        cpath = failures_dir / f"{doc.case_id}.md"
        case_paths[doc.case_id] = cpath
        rendered_files[cpath] = render_o07_template(
            "failure_case.md.j2",
            {"case": _case_doc_to_template_dict(doc)},
        )

    design_ctx = _build_design_context(
        manifest=manifest,
        summary=summary,
        inventory=inventory,
        r1_audit=r1_audit,
        public_holdout_rows=sorted_holdout_rows,
        author_commentary=author_commentary,
        metric_proposals=metric_proposals,
        incidents=incidents,
    )
    design_path = out_root / "design_9_4_9_5.md"
    rendered_files[design_path] = render_o07_template("design_section_9_4_9_5.md.j2", design_ctx)

    incident_paths: dict[str, Path] = {}
    if incidents:
        inc_dir = out_root / "incidents"
        inc_dir.mkdir(parents=True, exist_ok=True)
        for inc in sorted(incidents, key=lambda i: i.incident_id):
            ipath = inc_dir / f"{inc.incident_id}.md"
            incident_paths[inc.incident_id] = ipath
            rendered_files[ipath] = render_incident_postmortem_markdown(inc)

    # Run leak scanner BEFORE writing public outputs when enforce_leak_check is True.
    if enforce_leak_check:
        for fpath, text in rendered_files.items():
            scan = scan_public_markdown_for_leaks(
                text,
                forbidden_markers=forbidden_markers,
                forbidden_public_ips=forbidden_public_ips,
                raw_secrets=raw_secrets,
                file_name=fpath.name,
            )
            if not scan.ok:
                reasons = ", ".join(f"{f.channel}:{f.reason}" for f in scan.findings)
                raise ValueError(f"Public Markdown leak check failed for {fpath.name}: {reasons}")

    hashes: dict[str, str] = {}
    for fpath in sorted(rendered_files.keys()):
        content = rendered_files[fpath]
        fpath.write_text(content, encoding="utf-8")
        rel = str(fpath.relative_to(out_root))
        hashes[rel] = _sha256_bytes(content.encode("utf-8"))

    return RenderedO07Bundle(
        output_dir=out_root,
        index_path=index_path,
        case_paths=case_paths,
        design_path=design_path,
        incident_paths=incident_paths,
        file_sha256=hashes,
    )


# ---------------------------------------------------------------------------
# 10. Bidirectional markdown-it-py Bundle Auditor (07c, T01/T08/T09)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BundleAuditReport:
    """Bidirectional verification report parsing rendered O-07 Markdown via ``markdown-it-py``."""

    ok: bool
    index_doc_parity: BidirectionalParityResult
    file_doc_parity: BidirectionalParityResult
    design_doc_parity: BidirectionalParityResult
    fact_parity: BidirectionalParityResult
    link_errors: tuple[str, ...]
    value_errors: tuple[str, ...]
    leak_findings: tuple[LeakFinding, ...]
    errors: tuple[str, ...]


def _parse_opt_cell(text: str) -> str | None:
    stripped = text.strip()
    if stripped in ("", "n/a", "null", "None"):
        return None
    return stripped


def _parse_opt_int_cell(text: str) -> int | None:
    val = _parse_opt_cell(text)
    if val is None:
        return None
    return int(val) if val.lstrip("-").isdigit() else None


def verify_rendered_o07_bundle(
    output_dir: Path | str,
    *,
    inventory: FailureInventory,
    summary: Mapping[str, Any] | None = None,
    r1_audit: R1ManualAuditReport | None = None,
    public_holdout_rows: Sequence[Mapping[str, str]] | None = None,
    forbidden_markers: Sequence[str] = (),
    forbidden_public_ips: Sequence[str] = (),
    raw_secrets: Sequence[str] = (),
) -> BundleAuditReport:
    """Independently parse rendered O-07 Markdown via ``markdown-it-py`` and verify 1:1 parity.

    Catches:
    - Deleted case doc, duplicated case doc (even when total file count is unchanged!), extra file.
    - Deleted/duplicated/replaced nested criterion or finding fact inside any case doc.
    - Tampered link ``href`` target in ``failures/index.md`` or ``design_9_4_9_5.md``.
    - Tampered numeric values in ``design_9_4_9_5.md`` against ``summary`` / ``r1_audit``.
    - Secret, IPv4, holdout, or client marker leaks in text, links, images, HTML, or unused refs.
    """
    out_root = Path(output_dir)
    failures_dir = out_root / "failures"
    index_path = failures_dir / "index.md"
    design_path = out_root / "design_9_4_9_5.md"

    errors: list[str] = []
    link_errors: list[str] = []
    value_errors: list[str] = []
    all_leak_findings: list[LeakFinding] = []

    open_docs = [d for d in inventory.documents if d.bucket != "closed_holdout"]
    expected_case_ids = [d.case_id for d in open_docs]
    expected_fact_tuples = [
        (
            d.case_id,
            f.fact_id,
            f.fact_key.metric,
            f.fact_key.slice_kind,
            f.fact_key.tact,
            f.fact_key.criterion_number,
            f.fact_key.scope_kind,
            f.fact_key.scope_id,
            f.fact_key.model_call_id,
            f.fact_key.check_flag,
            f.fact_key.model_kind,
        )
        for d in open_docs
        for f in d.facts
    ]

    # 1. Parse failures/index.md
    index_case_ids: list[str] = []
    index_holdout_pairs: list[tuple[str, str]] = []
    if not index_path.is_file():
        errors.append("Missing failures/index.md")
    else:
        idx_text = index_path.read_text(encoding="utf-8")
        idx_leak = scan_public_markdown_for_leaks(
            idx_text,
            forbidden_markers=forbidden_markers,
            forbidden_public_ips=forbidden_public_ips,
            raw_secrets=raw_secrets,
            file_name="failures/index.md",
        )
        all_leak_findings.extend(idx_leak.findings)
        parsed_idx = parse_markdown_tables_and_links(idx_text)

        for tbl in parsed_idx.tables:
            if "case_id" in tbl.headers and "details" in tbl.headers:
                for rd, rlinks in zip(tbl.row_dicts, tbl.row_links, strict=True):
                    cid = rd["case_id"].strip()
                    index_case_ids.append(cid)
                    expected_href = f"{cid}.md"
                    det_links = rlinks.get("details") or ()
                    if len(det_links) != 1:
                        link_errors.append(
                            f"failures/index.md row {cid!r} expected 1 details link, found {len(det_links)}"
                        )
                    else:
                        actual_href = det_links[0].href
                        if actual_href != expected_href:
                            link_errors.append(
                                f"failures/index.md tampered href for {cid!r}: "
                                f"actual={actual_href!r} != expected={expected_href!r}"
                            )
                        elif not (failures_dir / actual_href).is_file():
                            link_errors.append(
                                f"failures/index.md broken link target {actual_href!r} does not exist"
                            )
            elif "incident_id" in tbl.headers and "details" in tbl.headers:
                for rd, rlinks in zip(tbl.row_dicts, tbl.row_links, strict=True):
                    iid = rd["incident_id"].strip()
                    expected_inc_href = f"../incidents/{iid}.md"
                    det_links = rlinks.get("details") or ()
                    if len(det_links) != 1:
                        link_errors.append(
                            f"failures/index.md incident row {iid!r} expected 1 details link, found {len(det_links)}"
                        )
                    else:
                        actual_href = det_links[0].href
                        if actual_href != expected_inc_href:
                            link_errors.append(
                                f"failures/index.md tampered incident href for {iid!r}: "
                                f"actual={actual_href!r} != expected={expected_inc_href!r}"
                            )
                        elif not (failures_dir / actual_href).resolve().is_file():
                            link_errors.append(
                                f"failures/index.md broken incident link target {actual_href!r} does not exist"
                            )
            elif tbl.headers == ("public_id", "outcome"):
                for rd in tbl.row_dicts:
                    index_holdout_pairs.append((rd["public_id"].strip(), rd["outcome"].strip()))

    index_doc_parity = verify_bidirectional_counter_parity(
        expected_case_ids, index_case_ids, label="index_documents"
    )
    if not index_doc_parity.ok:
        errors.append(
            f"Index document parity failed: missing={index_doc_parity.missing_keys}, "
            f"extra={index_doc_parity.extra_keys}, dups={index_doc_parity.duplicate_observed_keys}"
        )

    # 2. Parse every failures/*.md case file on disk
    disk_case_files = (
        sorted(p for p in failures_dir.glob("*.md") if p.name != "index.md") if failures_dir.is_dir() else []
    )

    parsed_file_case_ids: list[str] = []
    parsed_fact_tuples: list[tuple[Any, ...]] = []

    for cfile in disk_case_files:
        ctext = cfile.read_text(encoding="utf-8")
        cleak = scan_public_markdown_for_leaks(
            ctext,
            forbidden_markers=forbidden_markers,
            forbidden_public_ips=forbidden_public_ips,
            raw_secrets=raw_secrets,
            file_name=f"failures/{cfile.name}",
        )
        all_leak_findings.extend(cleak.findings)
        parsed_c = parse_markdown_tables_and_links(ctext)

        file_case_id: str | None = None
        for tbl in parsed_c.tables:
            if tbl.headers == ("field", "value"):
                for rd in tbl.row_dicts:
                    if rd.get("field") == "case_id":
                        file_case_id = rd["value"].strip()
                        break
            elif "fact_id" in tbl.headers and "metric" in tbl.headers and "criterion_number" in tbl.headers:
                for rd in tbl.row_dicts:
                    parsed_fact_tuples.append(
                        (
                            file_case_id or cfile.stem,
                            rd["fact_id"].strip(),
                            rd["metric"].strip(),
                            rd["slice_kind"].strip(),
                            _parse_opt_int_cell(rd["tact"]),
                            _parse_opt_int_cell(rd["criterion_number"]),
                            _parse_opt_cell(rd["scope_kind"]),
                            _parse_opt_cell(rd["scope_id"]),
                            _parse_opt_cell(rd["model_call_id"]),
                            _parse_opt_cell(rd["check_flag"]),
                            _parse_opt_cell(rd["model_kind"]),
                        )
                    )

        if file_case_id is None:
            errors.append(f"Case file failures/{cfile.name} missing Identity & Scope case_id.")
            parsed_file_case_ids.append(cfile.stem)
        else:
            parsed_file_case_ids.append(file_case_id)
            if file_case_id != cfile.stem:
                errors.append(
                    f"Case file filename/content mismatch: failures/{cfile.name} contains case_id={file_case_id!r}"
                )

    file_doc_parity = verify_bidirectional_counter_parity(
        expected_case_ids, parsed_file_case_ids, label="case_file_documents"
    )
    if not file_doc_parity.ok:
        errors.append(
            f"Case file document parity failed: missing={file_doc_parity.missing_keys}, "
            f"extra={file_doc_parity.extra_keys}, dups={file_doc_parity.duplicate_observed_keys}"
        )

    fact_parity = verify_bidirectional_counter_parity(
        expected_fact_tuples, parsed_fact_tuples, label="case_file_facts"
    )
    if not fact_parity.ok:
        errors.append(
            f"Nested fact parity failed: missing={len(fact_parity.missing_keys)}, "
            f"extra={len(fact_parity.extra_keys)}, dups={len(fact_parity.duplicate_observed_keys)}"
        )

    # 3. Parse design_9_4_9_5.md & verify §9.5 links + §9.4 numeric parity
    design_case_ids: list[str] = []
    design_holdout_pairs: list[tuple[str, str]] = []
    if not design_path.is_file():
        errors.append("Missing design_9_4_9_5.md")
    else:
        dtext = design_path.read_text(encoding="utf-8")
        dleak = scan_public_markdown_for_leaks(
            dtext,
            forbidden_markers=forbidden_markers,
            forbidden_public_ips=forbidden_public_ips,
            raw_secrets=raw_secrets,
            file_name="design_9_4_9_5.md",
        )
        all_leak_findings.extend(dleak.findings)
        parsed_d = parse_markdown_tables_and_links(dtext)

        parsed_metrics_by_name: dict[str, dict[str, str]] = {}
        parsed_kv_tables: dict[str, str] = {}
        parsed_cost_rows: list[dict[str, str]] = []

        for tbl in parsed_d.tables:
            if "case_id" in tbl.headers and "details" in tbl.headers:
                for rd, rlinks in zip(tbl.row_dicts, tbl.row_links, strict=True):
                    cid = rd["case_id"].strip()
                    design_case_ids.append(cid)
                    expected_href = f"failures/{cid}.md"
                    det_links = rlinks.get("details") or ()
                    if len(det_links) != 1 or det_links[0].href != expected_href:
                        actual_href_d: str | None = det_links[0].href if det_links else None
                        link_errors.append(
                            f"design_9_4_9_5.md tampered href for {cid!r}: "
                            f"actual={actual_href_d!r} != expected={expected_href!r}"
                        )
            elif "incident_id" in tbl.headers and "details" in tbl.headers:
                for rd, rlinks in zip(tbl.row_dicts, tbl.row_links, strict=True):
                    iid = rd["incident_id"].strip()
                    expected_inc_href = f"incidents/{iid}.md"
                    det_links = rlinks.get("details") or ()
                    if len(det_links) != 1 or det_links[0].href != expected_inc_href:
                        actual_href_inc: str | None = det_links[0].href if det_links else None
                        link_errors.append(
                            f"design_9_4_9_5.md tampered incident href for {iid!r}: "
                            f"actual={actual_href_inc!r} != expected={expected_inc_href!r}"
                        )
                    elif not (out_root / det_links[0].href).is_file():
                        link_errors.append(
                            f"design_9_4_9_5.md broken incident link target {det_links[0].href!r} does not exist"
                        )
            elif (
                "metric" in tbl.headers
                and "numerator" in tbl.headers
                and "denominator" in tbl.headers
                and "goal_attained" in tbl.headers
            ):
                for rd in tbl.row_dicts:
                    parsed_metrics_by_name[rd["metric"].strip()] = rd
            elif "level" in tbl.headers and "model_calls" in tbl.headers and "cost_usd" in tbl.headers:
                parsed_cost_rows.extend(tbl.row_dicts)
            elif tbl.headers == ("field", "value"):
                for rd in tbl.row_dicts:
                    parsed_kv_tables[rd["field"].strip()] = rd["value"].strip()
            elif tbl.headers == ("public_id", "outcome"):
                for rd in tbl.row_dicts:
                    design_holdout_pairs.append((rd["public_id"].strip(), rd["outcome"].strip()))

        if summary is not None:
            metric_rows_to_check: list[tuple[str, Mapping[str, Any]]] = []
            for sec_key in ("primary_metrics", "e2e_metrics"):
                sec = _as_mapping(summary.get(sec_key))
                for mname, mrow in sec.items():
                    if isinstance(mrow, Mapping):
                        metric_rows_to_check.append((str(mname), mrow))
            fmt_sec = _as_mapping(summary.get("format_metrics"))
            for fm_key in ("fmt-json", "fmt-schema"):
                frow = fmt_sec.get(fm_key)
                if isinstance(frow, Mapping):
                    metric_rows_to_check.append((fm_key, frow))

            for mname, mrow in metric_rows_to_check:
                rendered_row = parsed_metrics_by_name.get(mname)
                if rendered_row is None:
                    value_errors.append(f"design_9_4_9_5.md missing metric row {mname!r}")
                    continue
                exp_num = "n/a" if mrow.get("numerator") is None else str(mrow["numerator"])
                exp_den = "n/a" if mrow.get("denominator") is None else str(mrow["denominator"])
                if rendered_row["numerator"] != exp_num:
                    value_errors.append(
                        f"Metric {mname!r} numerator tampered: {rendered_row['numerator']!r} != {exp_num!r}"
                    )
                if rendered_row["denominator"] != exp_den:
                    value_errors.append(
                        f"Metric {mname!r} denominator tampered: {rendered_row['denominator']!r} != {exp_den!r}"
                    )
                if mrow.get("value") is not None:
                    exp_val = f"{float(mrow['value']) * 100.0:.2f}%"
                    if rendered_row["value"] != exp_val:
                        value_errors.append(
                            f"Metric {mname!r} value tampered: {rendered_row['value']!r} != {exp_val!r}"
                        )

            sys_sec = _as_mapping(summary.get("system"))
            if "failed" in sys_sec and parsed_kv_tables.get("system_failed") != str(sys_sec["failed"]):
                value_errors.append(
                    f"system_failed mismatch: {parsed_kv_tables.get('system_failed')!r} != {str(sys_sec['failed'])!r}"
                )
            if "release_blocked" in sys_sec and parsed_kv_tables.get("release_blocked") != str(
                bool(sys_sec["release_blocked"])
            ):
                value_errors.append(
                    f"release_blocked mismatch: {parsed_kv_tables.get('release_blocked')!r} != {str(bool(sys_sec['release_blocked']))!r}"
                )

            cost_sec_v = _as_mapping(summary.get("cost_and_latency"))
            cycle_cost_v = cost_sec_v.get("cycle")
            if isinstance(cycle_cost_v, Mapping):
                exp_cycle = _extract_cost_bucket_row(
                    "cycle", str(summary.get("run_id") or "cycle"), cycle_cost_v
                )
                rendered_cycle = next(
                    (r for r in parsed_cost_rows if r.get("level", "").strip() == "cycle"), None
                )
                if rendered_cycle is None:
                    value_errors.append("design_9_4_9_5.md missing cycle cost row")
                else:
                    if rendered_cycle["model_calls"].strip() != str(exp_cycle["model_calls"]):
                        value_errors.append(
                            f"Cycle model_calls tampered: {rendered_cycle['model_calls']!r} != {str(exp_cycle['model_calls'])!r}"
                        )
                    if rendered_cycle["judge_calls"].strip() != str(exp_cycle["judge_calls"]):
                        value_errors.append(
                            f"Cycle judge_calls tampered: {rendered_cycle['judge_calls']!r} != {str(exp_cycle['judge_calls'])!r}"
                        )
                    if exp_cycle["cost_usd"] is None:
                        if not rendered_cycle["cost_usd"].strip().startswith("NULL ("):
                            value_errors.append(
                                f"Cycle cost_usd expected NULL with reason, got {rendered_cycle['cost_usd']!r}"
                            )
                    else:
                        exp_cost_str = f"${float(exp_cycle['cost_usd']):.4f}"
                        if rendered_cycle["cost_usd"].strip() != exp_cost_str:
                            value_errors.append(
                                f"Cycle cost_usd tampered: {rendered_cycle['cost_usd']!r} != {exp_cost_str!r}"
                            )

        if r1_audit is not None:
            if parsed_kv_tables.get("coverage_fraction") != r1_audit.coverage_fraction:
                value_errors.append(
                    f"R1 coverage_fraction mismatch: {parsed_kv_tables.get('coverage_fraction')!r} != {r1_audit.coverage_fraction!r}"
                )
            if parsed_kv_tables.get("complete") != str(r1_audit.complete):
                value_errors.append(
                    f"R1 complete mismatch: {parsed_kv_tables.get('complete')!r} != {str(r1_audit.complete)!r}"
                )

    design_doc_parity = verify_bidirectional_counter_parity(
        expected_case_ids, design_case_ids, label="design_documents"
    )
    if not design_doc_parity.ok:
        errors.append(
            f"Design §9.5 document parity failed: missing={design_doc_parity.missing_keys}, "
            f"extra={design_doc_parity.extra_keys}, dups={design_doc_parity.duplicate_observed_keys}"
        )

    if public_holdout_rows is not None:
        exp_hpairs = [(str(r["public_id"]), str(r["outcome"])) for r in public_holdout_rows]
        idx_hp = verify_bidirectional_counter_parity(exp_hpairs, index_holdout_pairs, label="index_holdout")
        des_hp = verify_bidirectional_counter_parity(exp_hpairs, design_holdout_pairs, label="design_holdout")
        if not idx_hp.ok:
            errors.append(f"Index closed holdout parity failed: {idx_hp.multiplicity_mismatches}")
        if not des_hp.ok:
            errors.append(f"Design closed holdout parity failed: {des_hp.multiplicity_mismatches}")

    incidents_dir = out_root / "incidents"
    if incidents_dir.is_dir():
        for ifile in sorted(incidents_dir.glob("*.md")):
            itext = ifile.read_text(encoding="utf-8")
            ileak = scan_public_markdown_for_leaks(
                itext,
                forbidden_markers=forbidden_markers,
                forbidden_public_ips=forbidden_public_ips,
                raw_secrets=raw_secrets,
                file_name=f"incidents/{ifile.name}",
            )
            all_leak_findings.extend(ileak.findings)

    if link_errors:
        errors.extend(link_errors)
    if value_errors:
        errors.extend(value_errors)
    if all_leak_findings:
        errors.append(
            f"Public Markdown leak check found {len(all_leak_findings)} violation(s): "
            + ", ".join(f"{f.file_name}:{f.channel}:{f.reason}" for f in all_leak_findings)
        )

    ok = (
        len(errors) == 0
        and index_doc_parity.ok
        and file_doc_parity.ok
        and design_doc_parity.ok
        and fact_parity.ok
        and len(link_errors) == 0
        and len(value_errors) == 0
        and len(all_leak_findings) == 0
    )
    return BundleAuditReport(
        ok=ok,
        index_doc_parity=index_doc_parity,
        file_doc_parity=file_doc_parity,
        design_doc_parity=design_doc_parity,
        fact_parity=fact_parity,
        link_errors=tuple(link_errors),
        value_errors=tuple(value_errors),
        leak_findings=tuple(all_leak_findings),
        errors=tuple(errors),
    )


__all__ = [
    "HISTORICAL_MR1E_NOTE",
    "HISTORICAL_MR1E_RUN_ID",
    "PUBLIC_ROW_VALIDATION_ERROR_CODE",
    "BidirectionalParityResult",
    "BundleAuditReport",
    "DisclosureEvent",
    "DisclosureRegistry",
    "EvidenceClaimReason",
    "EvidenceClaimVerification",
    "ExplicitNullWithoutReasonError",
    "FactClassification",
    "FailureBucket",
    "FailureCaseDocument",
    "FailureDocStatus",
    "FailureEvidenceRef",
    "FailureFact",
    "FailureFactKey",
    "FailureInventory",
    "FailureUnitKey",
    "FallbackLogEntry",
    "HoldoutCandidate",
    "HoldoutRejection",
    "HoldoutSliceValidationResult",
    "IncidentImpactWindow",
    "IncidentPostmortem",
    "IncidentTimelineEntry",
    "LeakFinding",
    "ManualReviewDecision",
    "ManualVerificationEntry",
    "MarkdownLeakScanResult",
    "MissingActionProof",
    "Mr1eVerificationReport",
    "MultiplicityCheckResult",
    "OpenGapRecord",
    "OutcomeKind",
    "ParsedMarkdownDocument",
    "ParsedMarkdownImage",
    "ParsedMarkdownLink",
    "ParsedMarkdownTable",
    "PublicHoldoutOutcomeRow",
    "PublicRowFirewallResult",
    "R1ManualAuditReport",
    "R1VerdictKey",
    "RecoveryControlCheck",
    "RejectedPublicRowRecord",
    "RenderedO07Bundle",
    "ToolAttributionReport",
    "TwoStagePointerReason",
    "TwoStagePointerResult",
    "attribute_tool_or_delegate_failure",
    "audit_r1_manual_verification_by_key",
    "build_incident_postmortem",
    "dot_path_to_json_pointer",
    "extract_failure_inventory",
    "parse_markdown_tables_and_links",
    "parse_two_stage_path",
    "prove_missing_required_action",
    "render_incident_postmortem_markdown",
    "render_o07_bundle",
    "render_o07_template",
    "resolve_two_stage_pointer",
    "sanitize_public_prose_for_markdown",
    "scan_public_markdown_for_leaks",
    "validate_explicit_nulls_have_reasons",
    "validate_public_holdout_rows",
    "verify_bidirectional_counter_parity",
    "verify_evidence_claim",
    "verify_mr1e_trace_bundle",
    "verify_multiplicity_one",
    "verify_rendered_o07_bundle",
]

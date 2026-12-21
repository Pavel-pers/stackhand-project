"""U14: Pre-cleanup observations export, completeness verification, offline replay, and divergence diagnosis."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from stackhand.app.db import utc_now_iso
from stackhand.app.journal import (
    JournalError,
    JournalStore,
    ModelDispatchValidationRow,
    ReplayMismatchError,
    ReplayNotFoundError,
    RequestRecordRow,
    RequestWaitRow,
    StoredJournalEvent,
    assert_no_secrets,
)
from stackhand.handles.results import HandleError, HandleResult, Observation
from stackhand.observability.pointer import strict_json_equal

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_SCENARIO_CODE_TO_NODE_ISOLATE: dict[str, str] = {
    "MR-1e": "main/node-isolate/local/answer-from-return/01-disk-usage",
}

_BUILD_IDENTITY_FIELDS = frozenset(
    {
        "ollama_version",
        "model_name",
        "model_version",
        "model_digest",
        "gguf_sha256",
        "modelfile_hash",
        "prompt_hashes",
        "dataset_version",
        "dataset_hash",
        "sampling_params",
        "sandbox_images",
        "judge_config",
    }
)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ClientDataExportForbiddenError(JournalError, PermissionError):
    """Raised when attempting to export client-environment data to stand/eval observations."""


class ReplayIncompleteError(JournalError, LookupError):
    """Raised when exported observations have seq gaps, truncation, or unconfirmed boundaries."""


class ObservationsBundleError(JournalError, ValueError):
    """Raised when a persisted observations bundle on disk has invalid manifest or schema."""


# ---------------------------------------------------------------------------
# Manifest & Build Identity (docs/canon/contracts/eval-results.md)
# ---------------------------------------------------------------------------


class BuildIdentity(BaseModel):
    """Pinned model, Ollama, Modelfile, prompt, dataset, and stand environment versions."""

    model_config = ConfigDict(extra="forbid")

    ollama_version: str
    model_name: str
    model_digest: str
    modelfile_hash: str
    prompt_hashes: dict[str, str]
    dataset_version: str
    dataset_hash: str
    model_version: str | None = None
    gguf_sha256: str | None = None
    sampling_params: dict[str, Any] = Field(default_factory=dict)
    sandbox_images: dict[str, dict[str, str]] = Field(default_factory=dict)
    judge_config: dict[str, Any] | None = None

    @field_validator(
        "ollama_version",
        "model_name",
        "model_digest",
        "modelfile_hash",
        "dataset_version",
        "dataset_hash",
    )
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("BuildIdentity version/hash field must be non-empty.")
        return stripped

    @field_validator("gguf_sha256")
    @classmethod
    def _validate_gguf_sha256(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _HEX64_RE.match(value):
            raise ValueError("gguf_sha256 must be 64 lowercase hexadecimal characters.")
        return value

    @field_validator("prompt_hashes")
    @classmethod
    def _validate_prompt_hashes(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for role, digest in value.items():
            if not isinstance(role, str) or not role.strip():
                raise ValueError("prompt_hashes keys must be non-empty role names.")
            if not isinstance(digest, str) or not digest.strip():
                raise ValueError(f"prompt_hashes[{role!r}] must be a non-empty hash string.")
            cleaned[role.strip()] = digest.strip()
        return cleaned


class ManifestIdentity(BaseModel):
    """Eval run identity linking ``runs/<id>/observations`` to ``runs/<id>/manifest``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    test_id: str
    test_hash: str
    variant: str
    repeat: int = Field(ge=1)
    tact: int | None = Field(default=None, ge=1)
    seed: int | None = None
    scenario_code: str | None = None
    portion: str | None = None
    mode: Literal["node-isolate", "e2e", "system", "chain"] | None = None
    build: BuildIdentity

    @model_validator(mode="before")
    @classmethod
    def _pack_flat_build_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        if "build" in data:
            return data
        build_data = {k: v for k, v in data.items() if k in _BUILD_IDENTITY_FIELDS}
        if not build_data:
            return data
        rest = {k: v for k, v in data.items() if k not in _BUILD_IDENTITY_FIELDS}
        rest["build"] = build_data
        return rest

    @field_validator("run_id", "test_id", "variant")
    @classmethod
    def _require_non_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("ManifestIdentity identifier field must be non-empty.")
        return stripped

    @field_validator("test_hash")
    @classmethod
    def _validate_test_hash(cls, value: str) -> str:
        if not _HEX64_RE.match(value):
            raise ValueError("test_hash must be 64 lowercase hexadecimal characters (SHA-256).")
        return value

    @field_validator("repeat", "tact", "seed")
    @classmethod
    def _reject_bool_ints(cls, value: int | None) -> int | None:
        if isinstance(value, bool):
            raise TypeError("Integer manifest fields must not be booleans.")
        return value

    @property
    def ollama_version(self) -> str:
        return self.build.ollama_version

    @property
    def model_name(self) -> str:
        return self.build.model_name

    @property
    def model_digest(self) -> str:
        return self.build.model_digest

    @property
    def modelfile_hash(self) -> str:
        return self.build.modelfile_hash

    @property
    def prompt_hashes(self) -> dict[str, str]:
        return dict(self.build.prompt_hashes)

    @property
    def dataset_version(self) -> str:
        return self.build.dataset_version

    @property
    def dataset_hash(self) -> str:
        return self.build.dataset_hash


@dataclass(frozen=True)
class ManifestDiff:
    """Single version, hash, or parameter discrepancy between original and replay manifests."""

    field: str
    expected: Any
    actual: Any


def compare_manifest_identities(
    expected: ManifestIdentity,
    actual: ManifestIdentity,
) -> list[ManifestDiff]:
    """Compare original run manifest conditions against replay conditions and report every mismatch."""
    diffs: list[ManifestDiff] = []

    top_fields = ("test_id", "test_hash", "variant", "repeat", "tact", "seed")
    for fname in top_fields:
        exp_v = getattr(expected, fname)
        act_v = getattr(actual, fname)
        if exp_v != act_v:
            diffs.append(ManifestDiff(field=fname, expected=exp_v, actual=act_v))

    build_fields = (
        "ollama_version",
        "model_name",
        "model_version",
        "model_digest",
        "gguf_sha256",
        "modelfile_hash",
        "dataset_version",
        "dataset_hash",
        "sampling_params",
        "sandbox_images",
        "judge_config",
    )
    for bname in build_fields:
        exp_v = getattr(expected.build, bname)
        act_v = getattr(actual.build, bname)
        if exp_v != act_v:
            diffs.append(ManifestDiff(field=bname, expected=exp_v, actual=act_v))

    all_roles = sorted(set(expected.build.prompt_hashes) | set(actual.build.prompt_hashes))
    for role in all_roles:
        exp_h = expected.build.prompt_hashes.get(role)
        act_h = actual.build.prompt_hashes.get(role)
        if exp_h != act_h:
            diffs.append(ManifestDiff(field=f"prompt_hashes.{role}", expected=exp_h, actual=act_h))

    return diffs


# ---------------------------------------------------------------------------
# Scope Completeness & Observations Bundle Export / Load
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeCompleteness:
    """Per-scope ``(scope_kind, scope_id)`` boundary and ``seq`` contiguity proof."""

    scope_kind: str
    scope_id: str
    first_event_id: str | None
    first_seq: int | None
    last_event_id: str | None
    last_seq: int | None
    expected_seq_start: int
    expected_seq_end: int | None
    event_count: int
    missing_seqs: tuple[int, ...]
    duplicate_seqs: tuple[int, ...]
    has_gaps: bool
    terminal_event_id: str | None
    terminal_kind: str | None
    expected_terminal_kind: str | None
    terminal_confirmed: bool
    extraction_complete: bool
    incomplete_reason: str | None


@dataclass(frozen=True)
class ObservationsBundle:
    """Self-contained stand observations bundle surviving SQLite teardown / stand reset."""

    manifest: ManifestIdentity
    env: Literal["eval"]
    exported_at_utc: str
    scopes: dict[tuple[str, str], ScopeCompleteness]
    events: tuple[StoredJournalEvent, ...]
    malformed_line_count: int = 0
    dispatch_validations: tuple[dict[str, Any], ...] = ()
    request_records: tuple[dict[str, Any], ...] = ()
    request_waits: tuple[dict[str, Any], ...] = ()

    @property
    def is_complete(self) -> bool:
        return (
            self.malformed_line_count == 0
            and bool(self.scopes)
            and all(scope.extraction_complete for scope in self.scopes.values())
        )

    def events_for_scope(self, scope_kind: str, scope_id: str) -> list[StoredJournalEvent]:
        return [
            ev
            for ev in self.events
            if ev.scope_kind == scope_kind and ev.scope_id == scope_id
        ]

    def get_scope_completeness(
        self,
        scope_kind: str,
        scope_id: str,
    ) -> ScopeCompleteness | None:
        return self.scopes.get((scope_kind, scope_id))


def _serialize_stored_event(ev: StoredJournalEvent) -> dict[str, Any]:
    return {
        "event_id": ev.event_id,
        "schema_version": ev.schema_version,
        "env": ev.env,
        "series_id": ev.series_id,
        "scope_kind": ev.scope_kind,
        "scope_id": ev.scope_id,
        "seq": ev.seq,
        "public_seq": ev.public_seq,
        "ts": ev.ts,
        "observed_at_utc": ev.observed_at_utc,
        "clock_source": ev.clock_source,
        "kind": ev.kind,
        "session_id": ev.session_id,
        "operation_id": ev.operation_id,
        "server_id": ev.server_id,
        "role": ev.role,
        "turn_id": ev.turn_id,
        "run_id": ev.run_id,
        "call_id": ev.call_id,
        "parent_call_id": ev.parent_call_id,
        "model_call_id": ev.model_call_id,
        "attempt_no": ev.attempt_no,
        "message_id": ev.message_id,
        "request_id": ev.request_id,
        "is_fixture": ev.is_fixture,
        "fixture_ref": ev.fixture_ref,
        "trace_id": ev.trace_id,
        "span_id": ev.span_id,
        "parent_span_id": ev.parent_span_id,
        "trace_mode": ev.trace_mode,
        "duration_ns": ev.duration_ns,
        "duration_reason": ev.duration_reason,
        "sli_excluded": ev.sli_excluded,
        "correlation_status": ev.correlation_status,
        "payload": ev.payload,
    }


def _deserialize_stored_event(data: Mapping[str, Any]) -> StoredJournalEvent:
    required = ("event_id", "schema_version", "env", "scope_kind", "scope_id", "seq", "ts", "kind", "payload")
    for key in required:
        if key not in data:
            raise ObservationsBundleError(f"Serialized observation event missing required key {key!r}.")
    if not isinstance(data["payload"], dict):
        raise ObservationsBundleError("Serialized observation event payload must be a JSON object.")
    ev_env = str(data["env"])
    if ev_env != "eval":
        raise ClientDataExportForbiddenError(
            f"Client or non-eval event (env={ev_env!r}) is forbidden in stand observations bundle."
        )
    assert_no_secrets(data)
    schema_v = int(data["schema_version"])
    req_id = str(data["request_id"]) if data.get("request_id") is not None else None
    t_id = str(data["trace_id"]) if data.get("trace_id") is not None else None
    corr = data.get("correlation_status")
    if not isinstance(corr, str):
        if schema_v < 2 and req_id is None:
            corr = "legacy_uncorrelated"
        elif req_id is not None and t_id is not None:
            corr = "correlated"
        elif req_id is None and t_id is None:
            corr = "unbound"
        else:
            corr = "incomplete"
    return StoredJournalEvent(
        event_id=str(data["event_id"]),
        schema_version=schema_v,
        env=ev_env,
        scope_kind=str(data["scope_kind"]),
        scope_id=str(data["scope_id"]),
        seq=int(data["seq"]),
        public_seq=int(data["public_seq"]) if data.get("public_seq") is not None else None,
        ts=str(data["ts"]),
        kind=str(data["kind"]),
        payload=dict(data["payload"]),
        series_id=str(data["series_id"]) if data.get("series_id") is not None else None,
        session_id=str(data["session_id"]) if data.get("session_id") is not None else None,
        operation_id=str(data["operation_id"]) if data.get("operation_id") is not None else None,
        server_id=str(data["server_id"]) if data.get("server_id") is not None else None,
        role=str(data["role"]) if data.get("role") is not None else None,
        turn_id=str(data["turn_id"]) if data.get("turn_id") is not None else None,
        run_id=str(data["run_id"]) if data.get("run_id") is not None else None,
        call_id=str(data["call_id"]) if data.get("call_id") is not None else None,
        parent_call_id=str(data["parent_call_id"]) if data.get("parent_call_id") is not None else None,
        model_call_id=str(data["model_call_id"]) if data.get("model_call_id") is not None else None,
        attempt_no=int(data["attempt_no"]) if data.get("attempt_no") is not None else None,
        message_id=str(data["message_id"]) if data.get("message_id") is not None else None,
        is_fixture=bool(data.get("is_fixture", False)),
        fixture_ref=str(data["fixture_ref"]) if data.get("fixture_ref") is not None else None,
        trace_id=t_id,
        span_id=str(data["span_id"]) if data.get("span_id") is not None else None,
        request_id=req_id,
        parent_span_id=str(data["parent_span_id"]) if data.get("parent_span_id") is not None else None,
        trace_mode=str(data["trace_mode"]) if data.get("trace_mode") is not None else None,
        observed_at_utc=str(data["observed_at_utc"]) if data.get("observed_at_utc") is not None else None,
        clock_source=str(data["clock_source"]) if data.get("clock_source") is not None else None,
        duration_ns=int(data["duration_ns"]) if data.get("duration_ns") is not None else None,
        duration_reason=str(data["duration_reason"]) if data.get("duration_reason") is not None else None,
        sli_excluded=bool(data.get("sli_excluded", False)),
        correlation_status=corr,  # type: ignore[arg-type]
    )


def _evaluate_scope_completeness(
    scope_kind: str,
    scope_id: str,
    events: Sequence[StoredJournalEvent],
    *,
    expected_first_event_id: str | None = None,
    expected_last_event_id: str | None = None,
    expected_last_seq: int | None = None,
    expected_event_count: int | None = None,
    expected_terminal_kind: str | None = None,
    malformed_lines_present: bool = False,
) -> ScopeCompleteness:
    ordered = sorted(events, key=lambda e: (e.seq, e.event_id))
    event_count = len(ordered)

    if event_count == 0:
        missing = tuple(range(1, expected_last_seq + 1)) if expected_last_seq and expected_last_seq >= 1 else ()
        reason = (
            "truncated_observations_jsonl"
            if malformed_lines_present
            else (f"missing_seq_numbers:{list(missing)}" if missing else "empty_scope")
        )
        return ScopeCompleteness(
            scope_kind=scope_kind,
            scope_id=scope_id,
            first_event_id=None,
            first_seq=None,
            last_event_id=None,
            last_seq=None,
            expected_seq_start=1,
            expected_seq_end=expected_last_seq,
            event_count=0,
            missing_seqs=missing,
            duplicate_seqs=(),
            has_gaps=bool(missing or malformed_lines_present),
            terminal_event_id=None,
            terminal_kind=None,
            expected_terminal_kind=expected_terminal_kind,
            terminal_confirmed=False,
            extraction_complete=False,
            incomplete_reason=reason,
        )

    seq_counts: dict[int, int] = defaultdict(int)
    for ev in ordered:
        seq_counts[ev.seq] += 1
    duplicate_seqs = tuple(sorted(s for s, cnt in seq_counts.items() if cnt > 1))

    first_ev = ordered[0]
    last_ev = ordered[-1]
    seen_seqs = set(seq_counts.keys())
    target_end = max(
        last_ev.seq,
        expected_last_seq if expected_last_seq is not None else 0,
        expected_event_count if expected_event_count is not None else 0,
    )
    missing_seqs = tuple(sorted(set(range(1, target_end + 1)) - seen_seqs))

    reasons: list[str] = []
    if malformed_lines_present:
        reasons.append("truncated_observations_jsonl")
    if missing_seqs:
        reasons.append(f"missing_seq_numbers:{list(missing_seqs)}")
    if duplicate_seqs:
        reasons.append(f"duplicate_seq_numbers:{list(duplicate_seqs)}")
    if expected_first_event_id is not None and first_ev.event_id != expected_first_event_id:
        reasons.append("first_event_id_mismatch")
    if expected_last_event_id is not None and last_ev.event_id != expected_last_event_id:
        reasons.append("last_event_id_mismatch")
    if expected_event_count is not None and event_count != expected_event_count:
        reasons.append(f"event_count_mismatch:{event_count}!={expected_event_count}")

    terminal_confirmed = True
    if (
        expected_terminal_kind is not None
        and last_ev.kind != expected_terminal_kind
        and not any(e.kind == expected_terminal_kind for e in ordered)
    ):
        terminal_confirmed = False
        reasons.append(f"missing_expected_terminal:{expected_terminal_kind}")

    has_gaps = bool(
        missing_seqs
        or duplicate_seqs
        or malformed_lines_present
        or (expected_first_event_id is not None and first_ev.event_id != expected_first_event_id)
        or (expected_last_event_id is not None and last_ev.event_id != expected_last_event_id)
        or (expected_event_count is not None and event_count != expected_event_count)
    )
    extraction_complete = (event_count > 0) and (not has_gaps) and terminal_confirmed

    return ScopeCompleteness(
        scope_kind=scope_kind,
        scope_id=scope_id,
        first_event_id=first_ev.event_id,
        first_seq=first_ev.seq,
        last_event_id=last_ev.event_id,
        last_seq=last_ev.seq,
        expected_seq_start=1,
        expected_seq_end=target_end,
        event_count=event_count,
        missing_seqs=missing_seqs,
        duplicate_seqs=duplicate_seqs,
        has_gaps=has_gaps,
        terminal_event_id=last_ev.event_id,
        terminal_kind=last_ev.kind,
        expected_terminal_kind=expected_terminal_kind,
        terminal_confirmed=terminal_confirmed,
        extraction_complete=extraction_complete,
        incomplete_reason=";".join(reasons) if reasons else None,
    )


def save_observations_bundle(bundle: ObservationsBundle, output_dir: str | Path) -> Path:
    """Persist ``manifest.json``, ``observations.jsonl``, and ``completeness.json`` to ``output_dir``."""
    if bundle.env != "eval":
        raise ClientDataExportForbiddenError("Only env='eval' observations may be saved to stand bundles.")

    manifest_dict = bundle.manifest.model_dump(mode="json")
    assert_no_secrets(manifest_dict)
    for ev in bundle.events:
        if ev.env != "eval":
            raise ClientDataExportForbiddenError(
                f"Refusing to save client/non-eval event {ev.event_id!r} (env={ev.env!r})."
            )
        assert_no_secrets(_serialize_stored_event(ev))

    target_dir = Path(output_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    (target_dir / "manifest.json").write_text(
        json.dumps(manifest_dict, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    lines = [
        json.dumps(_serialize_stored_event(ev), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        for ev in bundle.events
    ]
    (target_dir / "observations.jsonl").write_text(
        ("\n".join(lines) + "\n") if lines else "",
        encoding="utf-8",
    )

    completeness_doc = {
        "run_id": bundle.manifest.run_id,
        "env": bundle.env,
        "exported_at_utc": bundle.exported_at_utc,
        "scopes": [
            {
                "scope_kind": sc.scope_kind,
                "scope_id": sc.scope_id,
                "first_event_id": sc.first_event_id,
                "first_seq": sc.first_seq,
                "last_event_id": sc.last_event_id,
                "last_seq": sc.last_seq,
                "expected_seq_start": sc.expected_seq_start,
                "expected_seq_end": sc.expected_seq_end,
                "event_count": sc.event_count,
                "missing_seqs": list(sc.missing_seqs),
                "duplicate_seqs": list(sc.duplicate_seqs),
                "has_gaps": sc.has_gaps,
                "terminal_event_id": sc.terminal_event_id,
                "terminal_kind": sc.terminal_kind,
                "expected_terminal_kind": sc.expected_terminal_kind,
                "terminal_confirmed": sc.terminal_confirmed,
                "extraction_complete": sc.extraction_complete,
                "incomplete_reason": sc.incomplete_reason,
            }
            for sc in bundle.scopes.values()
        ],
    }
    (target_dir / "completeness.json").write_text(
        json.dumps(completeness_doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if bundle.dispatch_validations:
        for dv in bundle.dispatch_validations:
            assert_no_secrets(dv)
        (target_dir / "model_dispatch_validations.json").write_text(
            json.dumps(list(bundle.dispatch_validations), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if bundle.request_records:
        for rr in bundle.request_records:
            assert_no_secrets(rr)
        (target_dir / "request_records.json").write_text(
            json.dumps(list(bundle.request_records), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    if bundle.request_waits:
        for rw in bundle.request_waits:
            assert_no_secrets(rw)
        (target_dir / "request_waits.json").write_text(
            json.dumps(list(bundle.request_waits), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return target_dir


def export_observations_bundle(
    store: JournalStore,
    *,
    scope_keys: Sequence[tuple[str, str]],
    manifest: ManifestIdentity,
    expected_terminal_kinds: Mapping[tuple[str, str], str] | None = None,
    output_dir: str | Path | None = None,
) -> ObservationsBundle:
    """Export stand observations from ``JournalStore`` BEFORE stand reset / SQLite cleanup.

    Enforces:
    - Strict ``env='eval'`` guard (refuses ``env='client'`` store or events).
    - Zero SSH secret leakage prior to serialization.
    - Per-scope contiguous ``seq == 1..N`` and boundary/terminal verification.
    """
    if store.env != "eval":
        raise ClientDataExportForbiddenError(
            "Exporting client-environment journal data to stand/eval observations is forbidden."
        )
    if not scope_keys:
        raise ValueError("scope_keys must include at least one (scope_kind, scope_id) pair.")

    assert_no_secrets(manifest.model_dump(mode="json"))

    seen_scope_keys: list[tuple[str, str]] = []
    for sk in scope_keys:
        if sk not in seen_scope_keys:
            seen_scope_keys.append(sk)

    all_events: list[StoredJournalEvent] = []
    scopes: dict[tuple[str, str], ScopeCompleteness] = {}

    for scope_kind, scope_id in seen_scope_keys:
        ev_list = store.list_events(scope_kind=scope_kind, scope_id=scope_id)
        for ev in ev_list:
            if ev.env != "eval":
                raise ClientDataExportForbiddenError(
                    f"Refusing to export event {ev.event_id!r} with env={ev.env!r}; "
                    "only env='eval' observations may leave the local contour."
                )
            assert_no_secrets(_serialize_stored_event(ev))

        expected_term = (
            expected_terminal_kinds.get((scope_kind, scope_id))
            if expected_terminal_kinds is not None
            else None
        )
        scopes[(scope_kind, scope_id)] = _evaluate_scope_completeness(
            scope_kind,
            scope_id,
            ev_list,
            expected_terminal_kind=expected_term,
        )
        all_events.extend(ev_list)

    all_events.sort(key=lambda e: (e.scope_kind, e.scope_id, e.seq, e.event_id))
    scope_set = set(seen_scope_keys)
    dispatch_validations: list[dict[str, Any]] = []
    request_records: list[dict[str, Any]] = []
    request_waits: list[dict[str, Any]] = []

    with Session(store.engine, expire_on_commit=False) as db_session:
        mdv_rows = db_session.scalars(
            select(ModelDispatchValidationRow).order_by(
                ModelDispatchValidationRow.scope_kind.asc(),
                ModelDispatchValidationRow.scope_id.asc(),
                ModelDispatchValidationRow.model_call_id.asc(),
            )
        ).all()
        for mrow in mdv_rows:
            if (mrow.scope_kind, mrow.scope_id) not in scope_set:
                continue
            first_prob = json.loads(mrow.first_problem) if mrow.first_problem else None
            dv_entry = {
                "scope_kind": mrow.scope_kind,
                "scope_id": mrow.scope_id,
                "model_call_id": mrow.model_call_id,
                "format_valid": mrow.format_valid,
                "fmt_json": mrow.fmt_json,
                "fmt_schema": mrow.fmt_schema,
                "executed": mrow.executed,
                "first_problem": first_prob,
                "linked_event_id": mrow.linked_event_id,
                "ts": mrow.ts,
            }
            assert_no_secrets(dv_entry)
            dispatch_validations.append(dv_entry)

        req_rows = db_session.scalars(
            select(RequestRecordRow).order_by(RequestRecordRow.request_id.asc())
        ).all()
        exported_req_ids: set[str] = set()
        for rrow in req_rows:
            if (rrow.scope_kind, rrow.scope_id) not in scope_set:
                continue
            exported_req_ids.add(rrow.request_id)
            rr_entry = {
                "request_id": rrow.request_id,
                "env": rrow.env,
                "scope_kind": rrow.scope_kind,
                "scope_id": rrow.scope_id,
                "session_id": rrow.session_id,
                "operation_id": rrow.operation_id,
                "preflight_operation_id": rrow.preflight_operation_id,
                "request_kind": rrow.request_kind,
                "trace_id": rrow.trace_id,
                "root_span_id": rrow.root_span_id,
                "trace_mode": rrow.trace_mode,
                "process_instance_id": rrow.process_instance_id,
                "started_at_utc": rrow.started_at_utc,
                "started_mono_ns": rrow.started_mono_ns,
                "ended_at_utc": rrow.ended_at_utc,
                "ended_mono_ns": rrow.ended_mono_ns,
                "outcome": rrow.outcome,
                "close_reason": rrow.close_reason,
                "response_message_id": rrow.response_message_id,
                "duration_ns": rrow.duration_ns,
                "duration_reason": rrow.duration_reason,
                "wait_ns": rrow.wait_ns,
                "wait_reason": rrow.wait_reason,
                "minimal_e2e_ns": rrow.minimal_e2e_ns,
                "minimal_e2e_reason": rrow.minimal_e2e_reason,
                "minimal_e2e_method": rrow.minimal_e2e_method,
                "eval_unit_ref": rrow.eval_unit_ref,
                "repeat_no": rrow.repeat_no,
                "sli_excluded": bool(rrow.sli_excluded),
            }
            assert_no_secrets(rr_entry)
            request_records.append(rr_entry)

        if exported_req_ids:
            wait_rows = db_session.scalars(
                select(RequestWaitRow)
                .where(RequestWaitRow.request_id.in_(sorted(exported_req_ids)))
                .order_by(RequestWaitRow.request_id.asc(), RequestWaitRow.wait_id.asc())
            ).all()
            for wrow in wait_rows:
                rw_entry = {
                    "request_id": wrow.request_id,
                    "wait_id": wrow.wait_id,
                    "wait_kind": wrow.wait_kind,
                    "presented_mono_ns": wrow.presented_mono_ns,
                    "resolved_mono_ns": wrow.resolved_mono_ns,
                    "close_kind": wrow.close_kind,
                    "process_instance_id": wrow.process_instance_id,
                }
                assert_no_secrets(rw_entry)
                request_waits.append(rw_entry)

    bundle = ObservationsBundle(
        manifest=manifest,
        env="eval",
        exported_at_utc=utc_now_iso(),
        scopes=scopes,
        events=tuple(all_events),
        malformed_line_count=0,
        dispatch_validations=tuple(dispatch_validations),
        request_records=tuple(request_records),
        request_waits=tuple(request_waits),
    )
    if output_dir is not None:
        save_observations_bundle(bundle, output_dir)
    return bundle


def load_observations_bundle(bundle_dir: str | Path) -> ObservationsBundle:
    """Reload a saved ``runs/<id>/observations`` bundle from disk and re-verify completeness."""
    root = Path(bundle_dir)
    manifest_path = root / "manifest.json"
    obs_path = root / "observations.jsonl"
    comp_path = root / "completeness.json"

    if not manifest_path.is_file() or not obs_path.is_file():
        raise ObservationsBundleError(
            f"Observations bundle at {root} must contain manifest.json and observations.jsonl."
        )

    try:
        manifest_raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest = ManifestIdentity.model_validate(manifest_raw)
    except (OSError, ValueError, ValidationError) as exc:
        raise ObservationsBundleError(f"Invalid manifest.json in {root}: {exc}") from exc

    expected_scopes_meta: dict[tuple[str, str], dict[str, Any]] = {}
    exported_at_utc = utc_now_iso()
    if comp_path.is_file():
        try:
            comp_raw = json.loads(comp_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ObservationsBundleError(f"Invalid completeness.json in {root}: {exc}") from exc
        if comp_raw.get("env") != "eval":
            raise ClientDataExportForbiddenError(
                f"Loaded observations bundle env={comp_raw.get('env')!r} is not 'eval'."
            )
        if isinstance(comp_raw.get("exported_at_utc"), str):
            exported_at_utc = comp_raw["exported_at_utc"]
        for entry in comp_raw.get("scopes", []):
            key = (str(entry["scope_kind"]), str(entry["scope_id"]))
            expected_scopes_meta[key] = dict(entry)

    events: list[StoredJournalEvent] = []
    malformed_lines = 0
    raw_lines = obs_path.read_text(encoding="utf-8").splitlines()
    for line in raw_lines:
        if not line.strip():
            continue
        try:
            parsed = json.loads(line)
            if not isinstance(parsed, dict):
                malformed_lines += 1
                continue
        except ValueError:
            malformed_lines += 1
            continue
        ev = _deserialize_stored_event(parsed)
        events.append(ev)

    events_by_scope: dict[tuple[str, str], list[StoredJournalEvent]] = defaultdict(list)
    for ev in events:
        events_by_scope[(ev.scope_kind, ev.scope_id)].append(ev)

    all_scope_keys = list(expected_scopes_meta.keys())
    for sk in sorted(events_by_scope.keys()):
        if sk not in expected_scopes_meta:
            all_scope_keys.append(sk)

    scopes: dict[tuple[str, str], ScopeCompleteness] = {}
    for scope_kind, scope_id in all_scope_keys:
        meta = expected_scopes_meta.get((scope_kind, scope_id), {})
        scopes[(scope_kind, scope_id)] = _evaluate_scope_completeness(
            scope_kind,
            scope_id,
            events_by_scope.get((scope_kind, scope_id), []),
            expected_first_event_id=meta.get("first_event_id"),
            expected_last_event_id=meta.get("last_event_id"),
            expected_last_seq=meta.get("last_seq"),
            expected_event_count=meta.get("event_count"),
            expected_terminal_kind=meta.get("expected_terminal_kind"),
            malformed_lines_present=malformed_lines > 0,
        )

    dispatch_validations_loaded: list[dict[str, Any]] = []
    mdv_path = root / "model_dispatch_validations.json"
    if mdv_path.is_file():
        try:
            mdv_raw = json.loads(mdv_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ObservationsBundleError(f"Invalid model_dispatch_validations.json in {root}: {exc}") from exc
        if not isinstance(mdv_raw, list):
            raise ObservationsBundleError("model_dispatch_validations.json must be a JSON array.")
        for entry in mdv_raw:
            if isinstance(entry, dict):
                assert_no_secrets(entry)
                dispatch_validations_loaded.append(dict(entry))

    request_records_loaded: list[dict[str, Any]] = []
    rr_path = root / "request_records.json"
    if rr_path.is_file():
        try:
            rr_raw = json.loads(rr_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ObservationsBundleError(f"Invalid request_records.json in {root}: {exc}") from exc
        if not isinstance(rr_raw, list):
            raise ObservationsBundleError("request_records.json must be a JSON array.")
        for entry in rr_raw:
            if isinstance(entry, dict):
                assert_no_secrets(entry)
                request_records_loaded.append(dict(entry))

    request_waits_loaded: list[dict[str, Any]] = []
    rw_path = root / "request_waits.json"
    if rw_path.is_file():
        try:
            rw_raw = json.loads(rw_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ObservationsBundleError(f"Invalid request_waits.json in {root}: {exc}") from exc
        if not isinstance(rw_raw, list):
            raise ObservationsBundleError("request_waits.json must be a JSON array.")
        for entry in rw_raw:
            if isinstance(entry, dict):
                assert_no_secrets(entry)
                request_waits_loaded.append(dict(entry))

    events.sort(key=lambda e: (e.scope_kind, e.scope_id, e.seq, e.event_id))
    return ObservationsBundle(
        manifest=manifest,
        env="eval",
        exported_at_utc=exported_at_utc,
        scopes=scopes,
        events=tuple(events),
        malformed_line_count=malformed_lines,
        dispatch_validations=tuple(dispatch_validations_loaded),
        request_records=tuple(request_records_loaded),
        request_waits=tuple(request_waits_loaded),
    )


# ---------------------------------------------------------------------------
# Offline Replay Extraction & Handle Executor (Real Group H Observation/HandleError)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayedObservation:
    """Validated offline tool outcome extracted from an ``ObservationsBundle`` with zero SSH."""

    event_id: str
    session_id: str
    seq: int
    ts: str
    run_id: str | None
    call_id: str
    parent_call_id: str | None
    model_call_id: str | None
    server_id: str | None
    name: str
    args: dict[str, Any]
    outcome: Literal["ok", "error"]
    observation: Observation | None
    handle_error: HandleError | None
    raw_result: dict[str, Any] | None
    source_is_fixture: bool
    source_fixture_ref: str | None
    replay_is_fixture: bool
    replay_fixture_ref: str
    trace_id: str | None
    span_id: str | None

    def to_handle_result(self) -> HandleResult:
        """Return canonical Group H ``Observation`` or ``HandleError``."""
        if self.outcome == "ok":
            if self.observation is None:
                raise ReplayMismatchError(
                    f"Tool {self.name!r} returned a non-handle payload that cannot convert to Observation."
                )
            return self.observation
        if self.handle_error is None:
            raise ReplayMismatchError(f"Tool {self.name!r} error payload is missing HandleError.")
        return self.handle_error

    def wire_content(self) -> str:
        """Return canonical compact wire JSON delivered to the model node."""
        if self.observation is not None:
            return self.observation.wire()
        if self.handle_error is not None:
            return self.handle_error.wire()
        return json.dumps(self.raw_result, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class ReplayCallAudit:
    """Immutable audit entry recorded by ``ReplayedHandleExecutor`` on every offline lookup."""

    session_id: str
    run_id: str | None
    call_id: str
    handle_name: str
    args: dict[str, Any]
    source_event_id: str
    outcome: Literal["ok", "error"]
    replay_is_fixture: bool
    replay_fixture_ref: str
    wire_content: str


def extract_replay_from_bundle(
    bundle: ObservationsBundle,
    *,
    session_id: str,
    run_id: str | None,
    call_id: str,
    expected_name: str,
    expected_args: Mapping[str, Any],
    require_complete_scope: bool = True,
) -> ReplayedObservation:
    """Extract an exact ``Observation`` or ``HandleError`` from ``bundle`` with zero SSH.

    Enforces:
    - Scope completeness verification (``ReplayIncompleteError`` if truncated/gapped).
    - Exact ``(session_id, run_id, call_id)`` match, including ``run_id=None`` for pre-agent
      ``delegate`` SSH ``infra`` failures (``ReplayNotFoundError`` on foreign ``run_id``).
    - Exact tool ``name`` and strict JSON ``args`` including ``window.start`` & ``window.end``
      (``ReplayMismatchError`` on mismatch).
    - Validation against real ``stackhand.handles.results.Observation`` / ``HandleError``.
    - Marks replay substitution ``replay_is_fixture=True`` with ``replay_fixture_ref``.
    """
    scope_comp = bundle.get_scope_completeness("session", session_id)
    if require_complete_scope:
        if bundle.malformed_line_count > 0:
            raise ReplayIncompleteError(
                f"Observations bundle has {bundle.malformed_line_count} truncated/malformed JSONL line(s)."
            )
        if scope_comp is None or not scope_comp.extraction_complete:
            reason = scope_comp.incomplete_reason if scope_comp is not None else "scope_not_in_bundle"
            missing = scope_comp.missing_seqs if scope_comp is not None else ()
            raise ReplayIncompleteError(
                f"Scope ('session', {session_id!r}) is incomplete ({reason}); missing_seqs={list(missing)}."
            )

    matches = [
        ev
        for ev in bundle.events_for_scope("session", session_id)
        if ev.kind == "tool.finished" and ev.call_id == call_id and ev.run_id == run_id
    ]

    if not matches:
        if scope_comp is None or not scope_comp.extraction_complete or bundle.malformed_line_count > 0:
            reason = scope_comp.incomplete_reason if scope_comp is not None else "scope_not_in_bundle"
            raise ReplayIncompleteError(
                f"Target tool.finished ({session_id!r}, run_id={run_id!r}, call_id={call_id!r}) "
                f"missing in incomplete scope ({reason})."
            )
        raise ReplayNotFoundError(
            f"No terminal tool.finished record for session={session_id!r}, "
            f"run_id={run_id!r}, call_id={call_id!r}."
        )

    if len(matches) > 1:
        raise ReplayMismatchError(
            f"Conflicting duplicate terminal tool.finished records for "
            f"session={session_id!r}, run_id={run_id!r}, call_id={call_id!r}."
        )

    ev = matches[0]
    payload = ev.payload
    recorded_name = payload.get("name")
    recorded_args = payload.get("args")
    if recorded_name != expected_name or not strict_json_equal(recorded_args, dict(expected_args)):
        raise ReplayMismatchError(
            f"Replay signature mismatch for call_id={call_id!r}: "
            f"expected ({expected_name!r}, {dict(expected_args)!r}), "
            f"found ({recorded_name!r}, {recorded_args!r})."
        )

    outcome = payload.get("outcome")
    observation: Observation | None = None
    handle_error: HandleError | None = None
    raw_result: dict[str, Any] | None = None

    if outcome == "ok":
        raw_res = payload.get("result")
        if not isinstance(raw_res, Mapping):
            raise ReplayMismatchError(f"tool.finished(ok) event {ev.event_id!r} missing object result.")
        raw_result = dict(raw_res)
        if isinstance(recorded_name, str) and "." in recorded_name:
            try:
                observation = Observation.model_validate(raw_result)
            except ValidationError as exc:
                raise ReplayMismatchError(
                    f"Recorded Observation.wire() for {recorded_name!r} failed H02 validation: {exc}"
                ) from exc
    elif outcome == "error":
        raw_err = payload.get("error")
        if not isinstance(raw_err, Mapping):
            raise ReplayMismatchError(f"tool.finished(error) event {ev.event_id!r} missing object error.")
        try:
            handle_error = HandleError.model_validate(dict(raw_err))
        except ValidationError as exc:
            raise ReplayMismatchError(
                f"Recorded HandleError for {recorded_name!r} failed H02 validation: {exc}"
            ) from exc
    else:
        raise ReplayMismatchError(f"Unsupported tool.finished outcome {outcome!r}.")

    return ReplayedObservation(
        event_id=ev.event_id,
        session_id=session_id,
        seq=ev.seq,
        ts=ev.ts,
        run_id=ev.run_id,
        call_id=call_id,
        parent_call_id=ev.parent_call_id,
        model_call_id=ev.model_call_id,
        server_id=ev.server_id,
        name=str(recorded_name),
        args=dict(recorded_args) if isinstance(recorded_args, Mapping) else dict(expected_args),
        outcome=outcome,
        observation=observation,
        handle_error=handle_error,
        raw_result=raw_result,
        source_is_fixture=ev.is_fixture,
        source_fixture_ref=ev.fixture_ref,
        replay_is_fixture=True,
        replay_fixture_ref=f"replay:{bundle.manifest.run_id}:{ev.event_id}",
        trace_id=ev.trace_id,
        span_id=ev.span_id,
    )


class ReplayedHandleExecutor:
    """Drop-in offline handle executor serving saved ``Observation`` / ``HandleError`` with zero SSH."""

    def __init__(
        self,
        bundle: ObservationsBundle,
        *,
        require_complete_scope: bool = True,
    ) -> None:
        self._bundle = bundle
        self._require_complete_scope = require_complete_scope
        self._audits: list[ReplayCallAudit] = []

    @property
    def bundle(self) -> ObservationsBundle:
        return self._bundle

    @property
    def recorded_calls(self) -> tuple[ReplayCallAudit, ...]:
        return tuple(self._audits)

    def execute_detailed(
        self,
        *,
        session_id: str,
        run_id: str | None,
        call_id: str,
        handle_name: str,
        args: Mapping[str, Any],
        replay_journal: JournalStore | None = None,
        replay_session_id: str | None = None,
    ) -> ReplayedObservation:
        """Resolve exact saved observation without SSH and optionally log into a separate replay journal."""
        replayed = extract_replay_from_bundle(
            self._bundle,
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            expected_name=handle_name,
            expected_args=args,
            require_complete_scope=self._require_complete_scope,
        )
        wire = replayed.wire_content()
        self._audits.append(
            ReplayCallAudit(
                session_id=session_id,
                run_id=run_id,
                call_id=call_id,
                handle_name=handle_name,
                args=dict(args),
                source_event_id=replayed.event_id,
                outcome=replayed.outcome,
                replay_is_fixture=replayed.replay_is_fixture,
                replay_fixture_ref=replayed.replay_fixture_ref,
                wire_content=wire,
            )
        )

        if replay_journal is not None:
            target_sid = replay_session_id or f"replay-{session_id}"
            if replayed.outcome == "ok":
                res_dict = (
                    json.loads(replayed.observation.wire())
                    if replayed.observation is not None
                    else replayed.raw_result
                )
                replay_journal.record_tool_finished(
                    target_sid,
                    call_id=call_id,
                    name=handle_name,
                    args=dict(args),
                    outcome="ok",
                    result=res_dict,
                    run_id=run_id,
                    parent_call_id=replayed.parent_call_id,
                    model_call_id=replayed.model_call_id,
                    server_id=replayed.server_id,
                    is_fixture=True,
                    fixture_ref=replayed.replay_fixture_ref,
                    trace_id=replayed.trace_id,
                    span_id=replayed.span_id,
                )
            else:
                assert replayed.handle_error is not None
                err_dict = json.loads(replayed.handle_error.wire())
                replay_journal.record_tool_finished(
                    target_sid,
                    call_id=call_id,
                    name=handle_name,
                    args=dict(args),
                    outcome="error",
                    error=err_dict,
                    run_id=run_id,
                    parent_call_id=replayed.parent_call_id,
                    model_call_id=replayed.model_call_id,
                    server_id=replayed.server_id,
                    is_fixture=True,
                    fixture_ref=replayed.replay_fixture_ref,
                    trace_id=replayed.trace_id,
                    span_id=replayed.span_id,
                )
        return replayed

    def execute(
        self,
        *,
        session_id: str,
        run_id: str | None,
        call_id: str,
        handle_name: str,
        args: Mapping[str, Any],
        replay_journal: JournalStore | None = None,
        replay_session_id: str | None = None,
    ) -> HandleResult:
        """Execute offline handle replay and return canonical ``Observation`` or ``HandleError``."""
        replayed = self.execute_detailed(
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            handle_name=handle_name,
            args=args,
            replay_journal=replay_journal,
            replay_session_id=replay_session_id,
        )
        return replayed.to_handle_result()

    async def execute_async(
        self,
        *,
        session_id: str,
        run_id: str | None,
        call_id: str,
        handle_name: str,
        args: Mapping[str, Any],
        replay_journal: JournalStore | None = None,
        replay_session_id: str | None = None,
    ) -> HandleResult:
        """Async drop-in wrapper around ``execute`` for LangGraph / Group A node replay."""
        return self.execute(
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            handle_name=handle_name,
            args=args,
            replay_journal=replay_journal,
            replay_session_id=replay_session_id,
        )


# ---------------------------------------------------------------------------
# First-Divergence Localization (docs/canon/design/runner.md, MR-1e, U-P3-T10)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DivergenceReport:
    """Pinpoints the first step where model input/output diverged from a handle observation."""

    session_id: str
    run_id: str | None
    call_id: str
    divergence_stage: Literal["none", "tool_handoff", "model_output", "incomplete_observation"]
    explanation: str
    tool_event_id: str | None
    tool_seq: int | None
    tool_name: str | None
    tool_args: dict[str, Any] | None
    replayed_observation: ReplayedObservation | None
    model_call_id: str | None
    turn_id: str | None
    model_event_id: str | None
    model_seq: int | None
    role: str | None
    trace_id: str | None
    span_id: str | None
    tool_trace_id: str | None
    tool_span_id: str | None
    model_input: dict[str, Any] | None
    model_output: dict[str, Any] | None
    input_has_time_marker: bool
    input_has_warnings: bool
    input_has_truncated: bool
    input_missing_expected: tuple[str, ...]
    output_missing_expected: tuple[str, ...]
    output_contains_forbidden: tuple[str, ...]
    scenario_code: str | None
    node_isolate_test_id: str | None


_TOOL_CALL_LIST_KEYS = frozenset({"tool_calls", "invalid_tool_calls", "ollama_tool_calls"})


def _strip_tool_call_list_ids(calls: Any) -> Any:
    if not isinstance(calls, (list, tuple)):
        return calls
    cleaned: list[Any] = []
    for item in calls:
        if isinstance(item, Mapping):
            cleaned.append({k: v for k, v in item.items() if k != "id"})
        else:
            cleaned.append(item)
    return cleaned


def _strip_message_transport_ids(msg: Any) -> Any:
    if not isinstance(msg, Mapping):
        return msg
    cleaned: dict[str, Any] = {}
    for k, v in msg.items():
        if k in ("tool_call_id", "ollama_local_tool_call_ids"):
            continue
        if k in _TOOL_CALL_LIST_KEYS:
            cleaned[k] = _strip_tool_call_list_ids(v)
        else:
            cleaned[k] = v
    return cleaned


def _strip_transport_ids_for_search(obj: Any) -> Any:
    """Exclude synthetic transport tool-call IDs (e.g. `local-<uuid4>`) from substring search.

    Preserves all semantic content (messages, tool names, tool arguments including any
    domain `id` fields, tool return payloads, and raw model text) without mutating `obj`.
    """
    if not isinstance(obj, Mapping):
        return obj
    cleaned: dict[str, Any] = {}
    for k, v in obj.items():
        if k == "ollama_local_tool_call_ids":
            continue
        if k in _TOOL_CALL_LIST_KEYS:
            cleaned[k] = _strip_tool_call_list_ids(v)
        elif k == "messages" and isinstance(v, (list, tuple)):
            cleaned[k] = [_strip_message_transport_ids(m) for m in v]
        else:
            cleaned[k] = v
    return cleaned


def _render_searchable_text(obj: Any) -> str:
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    return json.dumps(_strip_transport_ids_for_search(obj), ensure_ascii=False, sort_keys=True)


def _contains_truncated_flag(model_input_text: str, expected_truncated: bool) -> bool:
    flag_json = "true" if expected_truncated else "false"
    # Match both raw JSON ("truncated": true / "truncated":true) and escaped JSON (\"truncated\":true).
    patterns = (
        f'"truncated": {flag_json}',
        f'"truncated":{flag_json}',
        f'\\"truncated\\": {flag_json}',
        f'\\"truncated\\":{flag_json}',
        f"truncated={expected_truncated}",
    )
    lowered = model_input_text.lower()
    return any(pat.lower() in lowered for pat in patterns)


def diagnose_turn_divergence(
    bundle: ObservationsBundle,
    *,
    session_id: str,
    run_id: str | None,
    call_id: str,
    expected_name: str | None = None,
    expected_args: Mapping[str, Any] | None = None,
    answer_model_call_id: str | None = None,
    expected_substrings: Sequence[str] = (),
    forbidden_substrings: Sequence[str] = (),
    scenario_code: str | None = None,
    node_isolate_test_id: str | None = None,
) -> DivergenceReport:
    """Locate the first divergence between a handle reading and its follow-up model turn."""
    eff_code = scenario_code if scenario_code is not None else bundle.manifest.scenario_code
    eff_node_test = node_isolate_test_id
    if eff_node_test is None and eff_code is not None:
        eff_node_test = _SCENARIO_CODE_TO_NODE_ISOLATE.get(eff_code)

    scope_comp = bundle.get_scope_completeness("session", session_id)
    if (
        bundle.malformed_line_count > 0
        or scope_comp is None
        or not scope_comp.extraction_complete
    ):
        reason = scope_comp.incomplete_reason if scope_comp is not None else "scope_not_in_bundle"
        return DivergenceReport(
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            divergence_stage="incomplete_observation",
            explanation=f"Scope ('session', {session_id!r}) observations are incomplete: {reason}.",
            tool_event_id=None,
            tool_seq=None,
            tool_name=expected_name,
            tool_args=dict(expected_args) if expected_args is not None else None,
            replayed_observation=None,
            model_call_id=answer_model_call_id,
            turn_id=None,
            model_event_id=None,
            model_seq=None,
            role=None,
            trace_id=None,
            span_id=None,
            tool_trace_id=None,
            tool_span_id=None,
            model_input=None,
            model_output=None,
            input_has_time_marker=False,
            input_has_warnings=False,
            input_has_truncated=False,
            input_missing_expected=tuple(expected_substrings),
            output_missing_expected=tuple(expected_substrings),
            output_contains_forbidden=(),
            scenario_code=eff_code,
            node_isolate_test_id=eff_node_test,
        )

    session_events = bundle.events_for_scope("session", session_id)
    tool_candidates = [
        ev
        for ev in session_events
        if ev.kind == "tool.finished" and ev.call_id == call_id and ev.run_id == run_id
    ]
    if not tool_candidates:
        raise ReplayNotFoundError(
            f"No terminal tool.finished record for session={session_id!r}, "
            f"run_id={run_id!r}, call_id={call_id!r}."
        )
    tool_ev = tool_candidates[0]
    eff_name = expected_name if expected_name is not None else str(tool_ev.payload["name"])
    eff_args = expected_args if expected_args is not None else dict(tool_ev.payload["args"])

    replayed = extract_replay_from_bundle(
        bundle,
        session_id=session_id,
        run_id=run_id,
        call_id=call_id,
        expected_name=eff_name,
        expected_args=eff_args,
        require_complete_scope=True,
    )

    # Locate follow-up model turn after tool.finished.seq.
    model_finished_ev: StoredJournalEvent | None = None
    model_started_ev: StoredJournalEvent | None = None

    if answer_model_call_id is not None:
        fin_matches = [
            ev
            for ev in session_events
            if ev.kind == "model.finished"
            and ev.model_call_id == answer_model_call_id
            and ev.payload.get("status") == "ok"
        ]
        if not fin_matches:
            fin_matches = [
                ev
                for ev in session_events
                if ev.kind == "model.finished" and ev.model_call_id == answer_model_call_id
            ]
        if fin_matches:
            model_finished_ev = fin_matches[-1]
        start_matches = [
            ev
            for ev in session_events
            if ev.kind == "model.started" and ev.model_call_id == answer_model_call_id
        ]
        if start_matches:
            model_started_ev = start_matches[-1]
    else:
        for ev in session_events:
            if ev.seq <= tool_ev.seq:
                continue
            if ev.run_id != run_id:
                continue
            if ev.kind == "model.started" and model_started_ev is None:
                model_started_ev = ev
            if ev.kind == "model.finished":
                model_finished_ev = ev
                if ev.payload.get("status") == "ok":
                    break

    if model_finished_ev is None:
        raw_model_in = model_started_ev.payload.get("input") if model_started_ev else None
        return DivergenceReport(
            session_id=session_id,
            run_id=run_id,
            call_id=call_id,
            divergence_stage="incomplete_observation",
            explanation=(
                f"No follow-up model.finished event found after tool call {call_id!r} "
                f"(answer_model_call_id={answer_model_call_id!r})."
            ),
            tool_event_id=replayed.event_id,
            tool_seq=replayed.seq,
            tool_name=replayed.name,
            tool_args=replayed.args,
            replayed_observation=replayed,
            model_call_id=answer_model_call_id,
            turn_id=model_started_ev.turn_id if model_started_ev else None,
            model_event_id=None,
            model_seq=None,
            role=model_started_ev.role if model_started_ev else None,
            trace_id=model_started_ev.trace_id if model_started_ev else None,
            span_id=model_started_ev.span_id if model_started_ev else None,
            tool_trace_id=replayed.trace_id,
            tool_span_id=replayed.span_id,
            model_input=dict(raw_model_in) if isinstance(raw_model_in, Mapping) else None,
            model_output=None,
            input_has_time_marker=False,
            input_has_warnings=False,
            input_has_truncated=False,
            input_missing_expected=tuple(expected_substrings),
            output_missing_expected=tuple(expected_substrings),
            output_contains_forbidden=(),
            scenario_code=eff_code,
            node_isolate_test_id=eff_node_test,
        )

    raw_input = model_finished_ev.payload.get("input")
    if raw_input is None and model_started_ev is not None:
        raw_input = model_started_ev.payload.get("input")
    model_input = dict(raw_input) if isinstance(raw_input, Mapping) else None
    raw_output = model_finished_ev.payload.get("output")
    model_output = dict(raw_output) if isinstance(raw_output, Mapping) else None

    input_text = _render_searchable_text(model_input)
    output_text = _render_searchable_text(model_output)

    # Verify tool return handoff into model input.
    input_has_time_marker = True
    input_has_warnings = True
    input_has_truncated = True
    if replayed.observation is not None:
        obs = replayed.observation
        if obs.period is not None:
            input_has_time_marker = (
                obs.period.start in input_text and obs.period.end in input_text
            )
        elif obs.observed_at is not None:
            input_has_time_marker = obs.observed_at in input_text
        input_has_warnings = all(w in input_text for w in obs.warnings)
        input_has_truncated = _contains_truncated_flag(input_text, obs.truncated)
    elif replayed.handle_error is not None:
        err = replayed.handle_error
        input_has_time_marker = err.code in input_text and err.comment in input_text
        input_has_warnings = True
        input_has_truncated = True

    input_missing_expected = tuple(s for s in expected_substrings if s not in input_text)
    output_missing_expected = tuple(s for s in expected_substrings if s not in output_text)
    output_contains_forbidden = tuple(s for s in forbidden_substrings if s in output_text)

    handoff_ok = (
        input_has_time_marker
        and input_has_warnings
        and input_has_truncated
        and not input_missing_expected
    )

    if not handoff_ok:
        stage: Literal["none", "tool_handoff", "model_output", "incomplete_observation"] = "tool_handoff"
        explanation = (
            f"Tool return from {replayed.name} ({call_id}) did not reach model turn "
            f"{model_finished_ev.model_call_id} intact: "
            f"time_marker={input_has_time_marker}, warnings={input_has_warnings}, "
            f"truncated={input_has_truncated}, missing={list(input_missing_expected)}."
        )
    elif output_missing_expected or output_contains_forbidden:
        stage = "model_output"
        explanation = (
            f"First divergence on model output at {model_finished_ev.model_call_id} "
            f"(turn={model_finished_ev.turn_id}): model input contained exact handle return, "
            f"but output missed {list(output_missing_expected)} and/or emitted forbidden "
            f"{list(output_contains_forbidden)}."
        )
    else:
        stage = "none"
        explanation = (
            f"No divergence detected between handle return {call_id} and model turn "
            f"{model_finished_ev.model_call_id}."
        )

    return DivergenceReport(
        session_id=session_id,
        run_id=run_id,
        call_id=call_id,
        divergence_stage=stage,
        explanation=explanation,
        tool_event_id=replayed.event_id,
        tool_seq=replayed.seq,
        tool_name=replayed.name,
        tool_args=replayed.args,
        replayed_observation=replayed,
        model_call_id=model_finished_ev.model_call_id,
        turn_id=model_finished_ev.turn_id,
        model_event_id=model_finished_ev.event_id,
        model_seq=model_finished_ev.seq,
        role=model_finished_ev.role,
        trace_id=model_finished_ev.trace_id,
        span_id=model_finished_ev.span_id,
        tool_trace_id=replayed.trace_id,
        tool_span_id=replayed.span_id,
        model_input=model_input,
        model_output=model_output,
        input_has_time_marker=input_has_time_marker,
        input_has_warnings=input_has_warnings,
        input_has_truncated=input_has_truncated,
        input_missing_expected=input_missing_expected,
        output_missing_expected=output_missing_expected,
        output_contains_forbidden=output_contains_forbidden,
        scenario_code=eff_code,
        node_isolate_test_id=eff_node_test,
    )


__all__ = [
    "BuildIdentity",
    "ClientDataExportForbiddenError",
    "DivergenceReport",
    "ManifestDiff",
    "ManifestIdentity",
    "ObservationsBundle",
    "ObservationsBundleError",
    "ReplayCallAudit",
    "ReplayIncompleteError",
    "ReplayMismatchError",
    "ReplayNotFoundError",
    "ReplayedHandleExecutor",
    "ReplayedObservation",
    "ScopeCompleteness",
    "compare_manifest_identities",
    "diagnose_turn_divergence",
    "export_observations_bundle",
    "extract_replay_from_bundle",
    "load_observations_bundle",
    "save_observations_bundle",
]

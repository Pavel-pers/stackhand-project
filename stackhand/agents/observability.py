"""Group A observability bridge for O-02, O-03, and 04.6 replay sentinel.

Directly integrates:
- O-01 (`stackhand.observability.contracts`): `TelemetryParentContext`, `normalize_role_name`,
  `ReplaySentinelCredentials`, `SshAttemptRecord`, `ToolClass`, `NormalizedRole`,
  `OBSERVABILITY_SCHEMA_VERSION`.
- H-P14 (`stackhand.handles.telemetry`): `collect_ssh_attempts`, `SshConnectAttempt`,
  `HandleTelemetryMeta`, `SafeCoverageBounds`, `HandleExecutionOutcome`,
  `build_validation_error_meta`.
- U (`stackhand.app.journal.JournalStore`): forward-compatible signature-checked dispatch to
  `record_turn_started`, `record_turn_finished`, `record_state_read`, `record_state_write`,
  `record_ssh_attempt`, `close_interrupted_tool_span`, and extended kwargs on existing `record_*`
  methods (automatically activating full U methods once Group U merges).
"""

from __future__ import annotations

import hashlib
import inspect
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, cast, runtime_checkable
from uuid import uuid4
from weakref import WeakSet

from stackhand.app.journal import JournalStore, assert_no_secrets, redact_secrets
from stackhand.handles import get_handle
from stackhand.handles.telemetry import (
    HandleExecutionOutcome,
    HandleTelemetryMeta,
    SafeCoverageBounds,
    SshConnectAttempt,
    build_validation_error_meta,
    collect_ssh_attempts,
)
from stackhand.observability.contracts import (
    OBSERVABILITY_SCHEMA_VERSION,
    NormalizedRole,
    ReplaySentinelCredentials,
    SshAttemptOutcome,
    SshAttemptRecord,
    TelemetryParentContext,
    ToolClass,
    TraceMode,
    is_otel_span_id,
    is_otel_trace_id,
    is_safe_technical_id,
    make_local_trace_id,
    normalize_role_name,
)
from stackhand.observability.contracts import (
    is_replay_sentinel_credentials as _contracts_is_replay_sentinel_credentials,
)

from .serialization import dumps_model_json
from .types import RoleName

PROCESS_INSTANCE_ID: str = f"proc-{uuid4().hex}"
REPLAY_SENTINEL_DB_KEY: str = "<replay-in-memory-sentinel-no-ssh-key>"

StateWritePhase = Literal["proposed", "applied", "rejected"]

_REPLAY_PROPAGATE_ATTR: str = "__stackhand_replay_propagate__"
_REPLAY_PROPAGATE_FALLBACK_SET: WeakSet[BaseException] = WeakSet()


class ReplaySequenceExhaustedError(LookupError):
    """Raised when a deterministic O-04 replay sequence factory is exhausted (0 silent fallbacks)."""


class ReplayHandleError(RuntimeError):
    """Explicit offline replay handle failure that always propagates without live fallback or internal_error."""


def mark_replay_propagating_exception(exc: BaseException) -> BaseException:
    """Tag ``exc`` so Group A executors/graphs re-raise it directly instead of mapping to ``internal_error``."""
    try:
        setattr(exc, _REPLAY_PROPAGATE_ATTR, True)
    except AttributeError:
        try:
            _REPLAY_PROPAGATE_FALLBACK_SET.add(exc)
        except TypeError:
            pass
    return exc


def is_replay_propagating_exception(exc: BaseException) -> bool:
    """Return True iff ``exc`` originated from a strict O-04 ``replay_handle_handler`` and must propagate."""
    if isinstance(exc, ReplayHandleError):
        return True
    if getattr(exc, _REPLAY_PROPAGATE_ATTR, False) is True:
        return True
    try:
        return exc in _REPLAY_PROPAGATE_FALLBACK_SET
    except TypeError:
        return False


class ReplaySequenceFactory[T]:
    """Zero-argument deterministic sequence emitter for O-04 IDs and scenario timestamps."""

    def __init__(self, values: Sequence[T], *, label: str = "replay_sequence") -> None:
        self._items: tuple[T, ...] = tuple(values)
        self._label = label
        self._index = 0

    @property
    def label(self) -> str:
        return self._label

    @property
    def total(self) -> int:
        return len(self._items)

    @property
    def consumed(self) -> int:
        return self._index

    @property
    def remaining(self) -> int:
        return len(self._items) - self._index

    def __call__(self) -> T:
        if self._index >= len(self._items):
            raise ReplaySequenceExhaustedError(
                f"Replay sequence {self._label!r} exhausted after {len(self._items)} item(s)."
            )
        value = self._items[self._index]
        self._index += 1
        return value


def make_replay_sequence_factory[T](
    values: Sequence[T],
    *,
    label: str = "replay_sequence",
) -> ReplaySequenceFactory[T]:
    """Build a strict ordered zero-arg factory raising ``ReplaySequenceExhaustedError`` on exhaustion."""
    return ReplaySequenceFactory(values, label=label)


def invoke_flexible_id_factory(fn: Callable[..., str], *default_args: Any) -> str:
    """Invoke an ID factory supporting zero-arg ``() -> str``, ``StrictReplayIdQueue``, and positional callables."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*default_args)

    positional_params = [
        p
        for p in sig.parameters.values()
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    required_positional = [
        p for p in positional_params if p.default is inspect.Parameter.empty
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
    if not required_positional:
        if has_varargs:
            return fn(*default_args)
        return fn()
    if has_varargs:
        return fn(*default_args)
    return fn(*default_args[: len(positional_params)])

_SSH_OUTCOME_ALIASES: Mapping[str, SshAttemptOutcome] = {
    "ok": "ok",
    "auth_rejected": "auth_rejected",
    "auth-rejected": "auth_rejected",
    "auth_failed": "auth_rejected",
    "host_key_rejected": "host_key_rejected",
    "host-key-rejected": "host_key_rejected",
    "host_key_failed": "host_key_rejected",
    "timeout": "timeout",
    "unreachable": "unreachable",
    "connection_refused": "unreachable",
    "error": "unreachable",
    "key_parse_error": "key_parse_error",
    "key-parse-error": "key_parse_error",
    "cancelled": "cancelled",
}

_SAFE_TOOL_ARG_SCALAR_KEYS: frozenset[str] = frozenset(
    {
        "resource",
        "threshold_pct",
        "step",
        "section",
        "result",
        "status",
        "max_lines",
        "as_of",
        "kind",
    }
)

_SAFE_NUMERIC_SUMMARY_KEYS: frozenset[str] = frozenset(
    {
        "avg_pct",
        "max_pct",
        "min_pct",
        "p95_pct",
        "peak_pct",
        "pct",
        "cpu_pct",
        "ram_pct",
        "mem_pct",
        "used_pct",
        "free_pct",
        "load_1m",
        "load_5m",
        "load_15m",
        "value",
        "count",
        "total",
        "errors",
        "status_code",
        "http_status",
        "days_left",
    }
)

_SAFE_TELEMETRY_META_KEYS: tuple[str, ...] = (
    "tool_class",
    "source_kind",
    "observed_at",
    "window_start",
    "window_end",
    "coverage_known",
    "full_coverage",
    "covered_intervals",
    "uncovered_intervals",
    "gap_count",
    "has_warnings",
    "warnings_count",
    "truncated",
    "missing_reason",
    "pre_execution_invalid_param",
)

# Local fallback SSH-attempt collector used alongside H-P14 `collect_ssh_attempts()`.
_LOCAL_SSH_ATTEMPTS: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "_stackhand_agents_local_ssh_attempts",
    default=None,
)


def is_replay_sentinel_credentials(creds: Any) -> bool:
    """Return True iff ``creds`` is an explicit 04.6 in-memory replay sentinel."""
    if creds is None:
        return False
    return _contracts_is_replay_sentinel_credentials(creds) or (
        getattr(creds, "is_replay_sentinel", False) is True
    )


def normalize_ssh_attempt_outcome(outcome: str) -> SshAttemptOutcome:
    """Normalize SSH connect attempt outcome string to canonical OD-002 enum."""
    key = outcome.strip().lower() if isinstance(outcome, str) else ""
    return _SSH_OUTCOME_ALIASES.get(key, "unreachable")


def normalize_ssh_attempt_record(raw: Any) -> dict[str, Any]:
    """Convert an H-P14 ``SshConnectAttempt`` or mapping into a normalized OD-002 dict."""
    if hasattr(raw, "to_safe_dict") and callable(raw.to_safe_dict):
        data = dict(raw.to_safe_dict())
    elif isinstance(raw, Mapping):
        data = dict(raw)
    else:
        data = {
            "attempt_no": getattr(raw, "attempt_no", 1),
            "duration_ns": getattr(raw, "duration_ns", None),
            "outcome": getattr(raw, "outcome", "unreachable"),
            "terminates_retry": getattr(raw, "terminates_retry", False),
            "error_code": getattr(raw, "error_code", None),
        }

    attempt_no_raw = data.get("attempt_no", 1)
    attempt_no = int(attempt_no_raw) if isinstance(attempt_no_raw, int) and not isinstance(attempt_no_raw, bool) else 1
    dur_raw = data.get("duration_ns")
    duration_ns = int(dur_raw) if isinstance(dur_raw, int) and not isinstance(dur_raw, bool) and dur_raw >= 0 else None
    err_raw = data.get("error_code")
    error_code = str(redact_secrets(err_raw)) if isinstance(err_raw, str) and err_raw.strip() else None
    return {
        "attempt_no": attempt_no,
        "outcome": normalize_ssh_attempt_outcome(str(data.get("outcome", "unreachable"))),
        "duration_ns": duration_ns,
        "terminates_retry": bool(data.get("terminates_retry", False)),
        "error_code": error_code,
    }


def record_local_ssh_attempt(
    *,
    attempt_no: int,
    outcome: str,
    duration_ns: int | None = None,
    terminates_retry: bool = False,
    error_code: str | None = None,
) -> None:
    """Append an SSH attempt to the active local collector (useful in unit tests / pre-H-P14)."""
    bucket = _LOCAL_SSH_ATTEMPTS.get()
    if bucket is not None:
        bucket.append(
            normalize_ssh_attempt_record(
                {
                    "attempt_no": attempt_no,
                    "outcome": outcome,
                    "duration_ns": duration_ns,
                    "terminates_retry": terminates_retry,
                    "error_code": error_code,
                }
            )
        )


@contextmanager
def collect_ssh_attempts_compat() -> Iterator[list[dict[str, Any]]]:
    """Collect normalized SSH connect attempts from H-P14 ``collect_ssh_attempts`` and local collector."""
    collected: list[dict[str, Any]] = []

    def _on_handle_attempt(attempt: SshConnectAttempt) -> None:
        collected.append(normalize_ssh_attempt_record(attempt))

    token = _LOCAL_SSH_ATTEMPTS.set(collected)
    try:
        with collect_ssh_attempts(observer=_on_handle_attempt):
            yield collected
    finally:
        _LOCAL_SSH_ATTEMPTS.reset(token)


def extract_telemetry_meta_dict(raw_result: Any) -> dict[str, Any] | None:
    """Safely extract flat OD-002 ``HandleTelemetryMeta`` dict from ``raw_result.telemetry_meta``."""
    meta_obj = getattr(raw_result, "telemetry_meta", None)
    if meta_obj is None:
        return None
    if hasattr(meta_obj, "to_safe_dict") and callable(meta_obj.to_safe_dict):
        raw_dict = meta_obj.to_safe_dict()
    elif isinstance(meta_obj, Mapping):
        raw_dict = dict(meta_obj)
    else:
        return None
    if not isinstance(raw_dict, Mapping):
        return None
    cleaned = redact_secrets(dict(raw_dict))
    assert_no_secrets(cleaned)
    assert isinstance(cleaned, dict)
    return cleaned


def extract_parent_context_from_runtime(runtime: Any) -> TelemetryParentContext | None:
    """Extract explicit ``TelemetryParentContext`` from ``SessionRuntimeContext`` (never mutates span IDs)."""
    if runtime is None:
        return None
    raw = getattr(runtime, "telemetry_parent", None)
    if raw is None:
        raw = getattr(runtime, "parent_context", None)
    if raw is not None:
        if isinstance(raw, TelemetryParentContext):
            return raw
        req_id_raw = getattr(raw, "request_id", None)
        trace_id_raw = getattr(raw, "trace_id", None)
        trace_mode_raw = getattr(raw, "trace_mode", None)
        if (
            isinstance(req_id_raw, str)
            and is_safe_technical_id(req_id_raw)
            and isinstance(trace_id_raw, str)
            and trace_mode_raw in ("otel_eval", "local_client", "eval_untraced")
        ):
            mode = cast(TraceMode, trace_mode_raw)
            if mode == "otel_eval":
                return TelemetryParentContext(
                    request_id=req_id_raw,
                    trace_id=trace_id_raw,
                    trace_mode=mode,
                    root_span_id=getattr(raw, "root_span_id", None),
                    parent_span_id=getattr(raw, "parent_span_id", None),
                    parent_span=getattr(raw, "parent_span", None),
                )
            return TelemetryParentContext(
                request_id=req_id_raw,
                trace_id=trace_id_raw,
                trace_mode=mode,
            )
    req_id = getattr(runtime, "request_id", None)
    if isinstance(req_id, str) and is_safe_technical_id(req_id):
        return TelemetryParentContext(
            request_id=req_id,
            trace_id=make_local_trace_id(),
            trace_mode="local_client",
        )
    return None


def safe_summary_sha256(value: Any) -> str:
    """Compute a deterministic SHA-256 hex digest over a JSON-serializable object."""
    payload = dumps_model_json(value).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# Tool Classification & Safe OpenInference Input/Output Projections (O-03)
# ---------------------------------------------------------------------------


def classify_tool_name(name: str) -> ToolClass:
    """Classify an admitted tool/action name into the 5 canonical O-03 tool classes."""
    if name == "delegate":
        return "delegate"
    if name.startswith("insp."):
        return "handle_insp"
    if "." in name:
        try:
            handle = get_handle(name)
        except Exception:  # noqa: BLE001 — unknown handle defaults safely by prefix
            return "handle_b"
        if handle.kind == "A":
            return "handle_a"
        if handle.kind == "B":
            return "handle_b"
        return "handle_insp"
    return "role_action"


def build_safe_tool_input(name: str, args: Mapping[str, Any] | None) -> dict[str, Any]:
    """Build strictly allowlisted O-01/O-03 technical input summary (zero secrets, paths, IPs, or free text)."""
    tool_class = classify_tool_name(name)
    safe: dict[str, Any] = {"tool": name, "tool_class": tool_class}
    if not isinstance(args, Mapping):
        return safe

    window = args.get("window")
    if isinstance(window, Mapping):
        w_start = window.get("start")
        w_end = window.get("end")
        if isinstance(w_start, str) and w_start.strip():
            safe["window_start"] = w_start
        if isinstance(w_end, str) and w_end.strip():
            safe["window_end"] = w_end

    for key in _SAFE_TOOL_ARG_SCALAR_KEYS:
        if key in args and args[key] is not None:
            val = args[key]
            if isinstance(val, (str, int, float, bool)):
                safe[key] = val

    # Allowlisted non-sensitive structural indicators for role actions and path/site/filter args
    if name == "submit":
        raw_tags = args.get("tags")
        if isinstance(raw_tags, Sequence) and not isinstance(raw_tags, (str, bytes)):
            safe["tags"] = [str(t) for t in raw_tags if isinstance(t, str)]
    elif name == "confirmation":
        raw_tags_desc = args.get("tags-short-desc")
        if isinstance(raw_tags_desc, Mapping):
            safe["tags_count"] = len(raw_tags_desc)
    elif name == "delegate":
        safe["has_prompt"] = bool(args.get("prompt"))
    else:
        for redacted_key in ("path", "site", "filter", "unit", "job", "container"):
            if redacted_key in args and args[redacted_key] is not None:
                safe[f"has_{redacted_key}"] = True

    assert_no_secrets(safe)
    return safe


def _extract_safe_numeric_sample(data: Any) -> dict[str, Any] | None:
    """Extract allowlisted numeric measurement fields (without hostnames, paths, or log lines)."""
    candidates: list[Mapping[str, Any]] = []
    if isinstance(data, Mapping):
        candidates.append(data)
    elif isinstance(data, Sequence) and not isinstance(data, (str, bytes)):
        for item in data[:4]:
            if isinstance(item, Mapping):
                candidates.append(item)
                groups = item.get("groups")
                if isinstance(groups, Sequence) and not isinstance(groups, (str, bytes)):
                    for grp in groups[:4]:
                        if isinstance(grp, Mapping):
                            candidates.append(grp)
    sample: dict[str, Any] = {}
    for mapping in candidates:
        for key in _SAFE_NUMERIC_SUMMARY_KEYS:
            if key in mapping and key not in sample:
                val = mapping[key]
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    sample[key] = val
        if "unit" in mapping and "unit" not in sample and isinstance(mapping["unit"], str):
            unit_val = mapping["unit"]
            if len(unit_val) <= 16 and "/" not in unit_val:
                sample["unit"] = unit_val
        if "resource" in mapping and "resource" not in sample and isinstance(mapping["resource"], str):
            res_val = mapping["resource"]
            if len(res_val) <= 32 and "/" not in res_val:
                sample["resource"] = res_val
    return sample or None


def build_safe_tool_output(
    name: str,
    outcome: Literal["ok", "error"],
    result: Mapping[str, Any] | None = None,
    error: Mapping[str, Any] | None = None,
    telemetry_meta: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build strictly allowlisted O-01/O-03 technical output summary (zero logs, paths, comments, or secrets)."""
    tool_class = classify_tool_name(name)
    safe: dict[str, Any] = {
        "tool": name,
        "tool_class": tool_class,
        "outcome": outcome,
    }

    if outcome == "error":
        if isinstance(error, Mapping):
            code = error.get("code")
            if isinstance(code, str) and code:
                safe["code"] = code
            subcode = error.get("subcode")
            if isinstance(subcode, str) and subcode:
                safe["subcode"] = subcode
    elif isinstance(result, Mapping):
        if "." in name:
            observed_at = result.get("observed_at")
            if isinstance(observed_at, str) and observed_at.strip():
                safe["observed_at"] = observed_at
            window = result.get("window")
            if isinstance(window, Mapping):
                if isinstance(window.get("start"), str):
                    safe["window_start"] = window["start"]
                if isinstance(window.get("end"), str):
                    safe["window_end"] = window["end"]
            if isinstance(result.get("truncated"), bool):
                safe["truncated"] = result["truncated"]
            warnings = result.get("warnings")
            if isinstance(warnings, Sequence) and not isinstance(warnings, (str, bytes)):
                safe["warnings_count"] = len(warnings)
                safe["has_warnings"] = len(warnings) > 0
            data = result.get("data")
            if isinstance(data, Sequence) and not isinstance(data, (str, bytes)):
                safe["row_count"] = len(data)
            elif data is not None:
                safe["row_count"] = 1
            else:
                safe["row_count"] = 0
            numeric_sample = _extract_safe_numeric_sample(data)
            if numeric_sample is not None:
                safe["metrics"] = numeric_sample
        elif name == "delegate":
            for k in ("action", "kind", "run_id", "server_id"):
                val = result.get(k)
                if isinstance(val, str) and val:
                    safe[k] = val
        else:
            if isinstance(result.get("kind"), str):
                safe["kind"] = result["kind"]
            if isinstance(result.get("revision"), int) and not isinstance(result.get("revision"), bool):
                safe["revision"] = result["revision"]
            if isinstance(result.get("delivered_count"), int) and not isinstance(result.get("delivered_count"), bool):
                safe["delivered_count"] = result["delivered_count"]
            art = result.get("artifact")
            if isinstance(art, Mapping) and isinstance(art.get("tags"), Sequence):
                safe["tags"] = [str(t) for t in art["tags"] if isinstance(t, str)]

    if isinstance(telemetry_meta, Mapping):
        for key in _SAFE_TELEMETRY_META_KEYS:
            if key in telemetry_meta and telemetry_meta[key] is not None:
                safe[key] = deepcopy(telemetry_meta[key])
        ssh_attempts = telemetry_meta.get("ssh_attempts")
        if isinstance(ssh_attempts, Sequence) and not isinstance(ssh_attempts, (str, bytes)):
            safe["ssh_attempt_count"] = len(ssh_attempts)

    assert_no_secrets(safe)
    return safe


# ---------------------------------------------------------------------------
# Feature-Detected Safe Invocation Helper for JournalStore / External Sinks
# ---------------------------------------------------------------------------


def call_with_supported_kwargs(
    fn: Callable[..., Any],
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Invoke ``fn(*args, **filtered_kwargs)``, dropping unsupported kwargs when target predates OD-002."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)

    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kwargs)

    accepted = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **accepted)


def call_method_with_supported_kwargs(
    obj: Any,
    method_name: str,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Invoke ``getattr(obj, method_name)(*args, **filtered_kwargs)``, handling monkeypatched ``**kwargs`` wrappers."""
    fn = getattr(obj, method_name)
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*args, **kwargs)

    params = sig.parameters
    if not any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        accepted = {k: v for k, v in kwargs.items() if k in params}
        return fn(*args, **accepted)

    # If the instance attribute was monkeypatched with a `(*args, **kwargs)` wrapper around the
    # underlying class method, inspect the class method signature so unsupported OD-002 kwargs
    # are filtered BEFORE invoking the wrapper.
    cls_fn = getattr(type(obj), method_name, None)
    if callable(cls_fn) and cls_fn is not fn:
        try:
            cls_sig = inspect.signature(cls_fn)
        except (TypeError, ValueError):
            cls_sig = None
        if cls_sig is not None and not any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in cls_sig.parameters.values()
        ):
            accepted = {k: v for k, v in kwargs.items() if k in cls_sig.parameters}
            return fn(*args, **accepted)

    return fn(*args, **kwargs)


# ---------------------------------------------------------------------------
# Role Turn, State Read/Write, SSH Attempt & Interrupted-Span Sinks (OD-002)
# ---------------------------------------------------------------------------

RoleTurnEventKind = Literal[
    "turn.started",
    "turn.finished",
    "state.read",
    "state.write",
    "ssh.attempt",
    "tool.interrupted",
]


@dataclass(frozen=True)
class RoleTurnEventRecord:
    """One recorded OD-002 turn, state, SSH-attempt, or interrupted-tool event."""

    kind: RoleTurnEventKind
    scope_kind: str
    scope_id: str
    role: str | None
    turn_id: str | None
    run_id: str | None
    call_id: str | None
    payload: dict[str, Any]
    parent_context: TelemetryParentContext | None = None
    event_id: str | None = None


@runtime_checkable
class RoleTurnEventSink(Protocol):
    """Sink protocol for OD-002 role-turn lifecycle, state transitions, SSH attempts, and interrupted spans."""

    def on_turn_started(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        started_mono_ns: int | None = None,
        process_instance_id: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any: ...

    def on_turn_finished(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        role: str,
        turn_id: str,
        outcome: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        model_call_id: str | None = None,
        call_id: str | None = None,
        action_name: str | None = None,
        first_problem: Mapping[str, Any] | None = None,
        first_problem_path: str | None = None,
        error_code: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any: ...

    def on_state_read(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        scope: str,
        role: str,
        turn_id: str,
        field_name: str,
        source: str,
        run_id: str | None = None,
        source_version: str | None = None,
        safe_summary: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        snapshot_sha256: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any: ...

    def on_state_write(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        scope: str,
        role: str,
        turn_id: str | None,
        phase: StateWritePhase,
        field_name: str,
        run_id: str | None = None,
        call_id: str | None = None,
        version: str | None = None,
        before_safe: Mapping[str, Any] | None = None,
        after_safe: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any: ...

    def on_ssh_attempt(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        attempt_no: int,
        outcome: str,
        duration_ns: int | None = None,
        terminates_retry: bool = False,
        error_code: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any: ...

    def on_close_interrupted_tool_span(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        call_id: str,
        close_reason: str,
        run_id: str | None = None,
        closed_event_id: str | None = None,
    ) -> bool: ...


def _sanitize_optional_mapping(data: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if data is None:
        return None
    cleaned = redact_secrets(deepcopy(dict(data)))
    assert_no_secrets(cleaned)
    assert isinstance(cleaned, dict)
    return cleaned


class InMemoryRoleTurnEventSink:
    """In-memory collector for OD-002 turn/state/SSH/interrupted-tool records with strict secret checks."""

    def __init__(self) -> None:
        self.events: list[RoleTurnEventRecord] = []
        self.interrupted_spans: list[dict[str, Any]] = []

    def by_kind(self, kind: RoleTurnEventKind) -> list[RoleTurnEventRecord]:
        return [ev for ev in self.events if ev.kind == kind]

    def on_turn_started(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        started_mono_ns: int | None = None,
        process_instance_id: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> str:
        _ = ts
        norm_role = normalize_role_name(role)
        event_id = f"turn-evt-{uuid4().hex}"
        payload = {
            "role": norm_role,
            "turn_id": turn_id,
            "run_id": run_id,
            "parent_call_id": parent_call_id,
            "server_id": server_id,
            "node_name": node_name,
            "started_mono_ns": started_mono_ns,
            "process_instance_id": process_instance_id,
        }
        assert_no_secrets(payload)
        self.events.append(
            RoleTurnEventRecord(
                kind="turn.started",
                scope_kind=scope_kind,
                scope_id=scope_id,
                role=norm_role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=None,
                payload=payload,
                parent_context=parent_context,
                event_id=event_id,
            )
        )
        return event_id

    def on_turn_finished(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        role: str,
        turn_id: str,
        outcome: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        model_call_id: str | None = None,
        call_id: str | None = None,
        action_name: str | None = None,
        first_problem: Mapping[str, Any] | None = None,
        first_problem_path: str | None = None,
        error_code: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> str:
        _ = ts
        norm_role = normalize_role_name(role)
        event_id = f"turn-evt-{uuid4().hex}"
        payload = {
            "role": norm_role,
            "turn_id": turn_id,
            "run_id": run_id,
            "parent_call_id": parent_call_id,
            "server_id": server_id,
            "node_name": node_name,
            "outcome": outcome,
            "duration_ns": duration_ns,
            "duration_reason": duration_reason,
            "next_node": next_node,
            "transition_reason": transition_reason,
            "wait_id": wait_id,
            "close_reason": close_reason,
            "model_call_id": model_call_id,
            "call_id": call_id,
            "action_name": action_name,
            "first_problem": _sanitize_optional_mapping(first_problem),
            "first_problem_path": first_problem_path,
            "error_code": error_code,
        }
        assert_no_secrets(payload)
        self.events.append(
            RoleTurnEventRecord(
                kind="turn.finished",
                scope_kind=scope_kind,
                scope_id=scope_id,
                role=norm_role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                payload=payload,
                parent_context=parent_context,
                event_id=event_id,
            )
        )
        return event_id

    def on_state_read(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        scope: str,
        role: str,
        turn_id: str,
        field_name: str,
        source: str,
        run_id: str | None = None,
        source_version: str | None = None,
        safe_summary: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        snapshot_sha256: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> str:
        _ = ts
        norm_role = normalize_role_name(role)
        event_id = f"state-read-{uuid4().hex}"
        payload = {
            "scope": scope,
            "role": norm_role,
            "turn_id": turn_id,
            "run_id": run_id,
            "field_name": field_name,
            "source": source,
            "source_version": source_version,
            "safe_summary": _sanitize_optional_mapping(safe_summary),
            "snapshot_event_id": snapshot_event_id,
            "snapshot_sha256": snapshot_sha256,
        }
        assert_no_secrets(payload)
        self.events.append(
            RoleTurnEventRecord(
                kind="state.read",
                scope_kind=scope_kind,
                scope_id=scope_id,
                role=norm_role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=None,
                payload=payload,
                parent_context=parent_context,
                event_id=event_id,
            )
        )
        return event_id

    def on_state_write(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        scope: str,
        role: str,
        turn_id: str | None,
        phase: StateWritePhase,
        field_name: str,
        run_id: str | None = None,
        call_id: str | None = None,
        version: str | None = None,
        before_safe: Mapping[str, Any] | None = None,
        after_safe: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> str:
        _ = ts
        norm_role = normalize_role_name(role)
        event_id = f"state-write-{uuid4().hex}"
        payload = {
            "scope": scope,
            "role": norm_role,
            "turn_id": turn_id,
            "run_id": run_id,
            "call_id": call_id,
            "phase": phase,
            "field_name": field_name,
            "version": version,
            "before_safe": _sanitize_optional_mapping(before_safe),
            "after_safe": _sanitize_optional_mapping(after_safe),
            "snapshot_event_id": snapshot_event_id,
            "next_node": next_node,
            "transition_reason": transition_reason,
            "wait_id": wait_id,
            "close_reason": close_reason,
        }
        assert_no_secrets(payload)
        self.events.append(
            RoleTurnEventRecord(
                kind="state.write",
                scope_kind=scope_kind,
                scope_id=scope_id,
                role=norm_role,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                payload=payload,
                parent_context=parent_context,
                event_id=event_id,
            )
        )
        return event_id

    def on_ssh_attempt(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        attempt_no: int,
        outcome: str,
        duration_ns: int | None = None,
        terminates_retry: bool = False,
        error_code: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> str:
        _ = ts
        event_id = f"ssh-attempt-{uuid4().hex}"
        norm = normalize_ssh_attempt_record(
            {
                "attempt_no": attempt_no,
                "outcome": outcome,
                "duration_ns": duration_ns,
                "terminates_retry": terminates_retry,
                "error_code": error_code,
            }
        )
        payload = {
            **norm,
            "run_id": run_id,
            "call_id": call_id,
            "turn_id": turn_id,
        }
        assert_no_secrets(payload)
        self.events.append(
            RoleTurnEventRecord(
                kind="ssh.attempt",
                scope_kind=scope_kind,
                scope_id=scope_id,
                role=None,
                turn_id=turn_id,
                run_id=run_id,
                call_id=call_id,
                payload=payload,
                parent_context=parent_context,
                event_id=event_id,
            )
        )
        return event_id

    def on_close_interrupted_tool_span(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        call_id: str,
        close_reason: str,
        run_id: str | None = None,
        closed_event_id: str | None = None,
    ) -> bool:
        rec = {
            "scope_kind": scope_kind,
            "scope_id": scope_id,
            "run_id": run_id,
            "call_id": call_id,
            "close_reason": close_reason,
            "closed_event_id": closed_event_id,
        }
        self.interrupted_spans.append(rec)
        self.events.append(
            RoleTurnEventRecord(
                kind="tool.interrupted",
                scope_kind=scope_kind,
                scope_id=scope_id,
                role=None,
                turn_id=None,
                run_id=run_id,
                call_id=call_id,
                payload=rec,
            )
        )
        return True


class JournalStoreRoleTurnEventSink:
    """Production adapter forwarding OD-002 turn/state/SSH/interrupted-tool calls to U ``JournalStore``."""

    def __init__(
        self,
        store: JournalStore,
        *,
        clock_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._clock_fn = clock_fn

    @property
    def store(self) -> JournalStore:
        return self._store

    @property
    def clock_fn(self) -> Callable[[], datetime] | None:
        return self._clock_fn

    def _resolve_ts(self, ts: datetime | str | None) -> datetime | str:
        if ts is not None:
            return ts
        if self._clock_fn is not None:
            return self._clock_fn()
        return datetime.now(UTC)

    def on_turn_started(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        role: str,
        turn_id: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        started_mono_ns: int | None = None,
        process_instance_id: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any:
        fn = getattr(self._store, "record_turn_started", None)
        if not callable(fn):
            return None
        return call_with_supported_kwargs(
            fn,
            scope_kind,
            scope_id,
            role=normalize_role_name(role),
            turn_id=turn_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            node_name=node_name,
            started_mono_ns=started_mono_ns,
            process_instance_id=process_instance_id,
            ts=self._resolve_ts(ts),
            parent_context=parent_context,
        )

    def on_turn_finished(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        role: str,
        turn_id: str,
        outcome: str,
        run_id: str | None = None,
        parent_call_id: str | None = None,
        server_id: str | None = None,
        node_name: str | None = None,
        duration_ns: int | None = None,
        duration_reason: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        model_call_id: str | None = None,
        call_id: str | None = None,
        action_name: str | None = None,
        first_problem: Mapping[str, Any] | None = None,
        first_problem_path: str | None = None,
        error_code: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any:
        fn = getattr(self._store, "record_turn_finished", None)
        if not callable(fn):
            return None
        return call_with_supported_kwargs(
            fn,
            scope_kind,
            scope_id,
            role=normalize_role_name(role),
            turn_id=turn_id,
            run_id=run_id,
            parent_call_id=parent_call_id,
            server_id=server_id,
            node_name=node_name,
            outcome=outcome,
            duration_ns=duration_ns,
            duration_reason=duration_reason,
            next_node=next_node,
            transition_reason=transition_reason,
            wait_id=wait_id,
            close_reason=close_reason,
            model_call_id=model_call_id,
            call_id=call_id,
            action_name=action_name,
            first_problem=_sanitize_optional_mapping(first_problem),
            first_problem_path=first_problem_path,
            error_code=error_code,
            ts=self._resolve_ts(ts),
            parent_context=parent_context,
        )

    def on_state_read(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        scope: str,
        role: str,
        turn_id: str,
        field_name: str,
        source: str,
        run_id: str | None = None,
        source_version: str | None = None,
        safe_summary: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        snapshot_sha256: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any:
        fn = getattr(self._store, "record_state_read", None)
        if not callable(fn):
            return None
        return call_with_supported_kwargs(
            fn,
            scope_kind,
            scope_id,
            scope=scope,
            role=normalize_role_name(role),
            turn_id=turn_id,
            run_id=run_id,
            field_name=field_name,
            source=source,
            source_version=source_version,
            safe_summary=_sanitize_optional_mapping(safe_summary),
            snapshot_event_id=snapshot_event_id,
            snapshot_sha256=snapshot_sha256,
            ts=self._resolve_ts(ts),
            parent_context=parent_context,
        )

    def on_state_write(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        scope: str,
        role: str,
        turn_id: str | None,
        phase: StateWritePhase,
        field_name: str,
        run_id: str | None = None,
        call_id: str | None = None,
        version: str | None = None,
        before_safe: Mapping[str, Any] | None = None,
        after_safe: Mapping[str, Any] | None = None,
        snapshot_event_id: str | None = None,
        next_node: str | None = None,
        transition_reason: str | None = None,
        wait_id: str | None = None,
        close_reason: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any:
        fn = getattr(self._store, "record_state_write", None)
        if not callable(fn):
            return None
        return call_with_supported_kwargs(
            fn,
            scope_kind,
            scope_id,
            scope=scope,
            role=normalize_role_name(role),
            turn_id=turn_id,
            run_id=run_id,
            call_id=call_id,
            phase=phase,
            field_name=field_name,
            version=version,
            before_safe=_sanitize_optional_mapping(before_safe),
            after_safe=_sanitize_optional_mapping(after_safe),
            snapshot_event_id=snapshot_event_id,
            next_node=next_node,
            transition_reason=transition_reason,
            wait_id=wait_id,
            close_reason=close_reason,
            ts=self._resolve_ts(ts),
            parent_context=parent_context,
        )

    def on_ssh_attempt(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        attempt_no: int,
        outcome: str,
        duration_ns: int | None = None,
        terminates_retry: bool = False,
        error_code: str | None = None,
        run_id: str | None = None,
        call_id: str | None = None,
        turn_id: str | None = None,
        ts: datetime | str | None = None,
        parent_context: TelemetryParentContext | None = None,
    ) -> Any:
        fn = getattr(self._store, "record_ssh_attempt", None)
        if not callable(fn):
            return None
        norm = normalize_ssh_attempt_record(
            {
                "attempt_no": attempt_no,
                "outcome": outcome,
                "duration_ns": duration_ns,
                "terminates_retry": terminates_retry,
                "error_code": error_code,
            }
        )
        return call_with_supported_kwargs(
            fn,
            scope_kind,
            scope_id,
            attempt_no=norm["attempt_no"],
            outcome=norm["outcome"],
            duration_ns=norm["duration_ns"],
            terminates_retry=norm["terminates_retry"],
            error_code=norm["error_code"],
            run_id=run_id,
            call_id=call_id,
            turn_id=turn_id,
            ts=self._resolve_ts(ts),
            parent_context=parent_context,
        )

    def on_close_interrupted_tool_span(
        self,
        *,
        scope_kind: str = "session",
        scope_id: str,
        call_id: str,
        close_reason: str,
        run_id: str | None = None,
        closed_event_id: str | None = None,
    ) -> bool:
        fn = getattr(self._store, "close_interrupted_tool_span", None)
        if not callable(fn):
            return False
        res = call_with_supported_kwargs(
            fn,
            scope_kind,
            scope_id,
            run_id=run_id,
            call_id=call_id,
            close_reason=close_reason,
            closed_event_id=closed_event_id,
        )
        return bool(res)


class CompositeRoleTurnEventSink:
    """Fan-out ``RoleTurnEventSink`` delivering every OD-002 turn/state/SSH event to multiple sinks."""

    def __init__(self, sinks: tuple[RoleTurnEventSink, ...]) -> None:
        self._sinks = sinks

    def on_turn_started(self, **kwargs: Any) -> Any:
        first: Any = None
        for sink in self._sinks:
            res = sink.on_turn_started(**kwargs)
            if first is None and res is not None:
                first = res
        return first

    def on_turn_finished(self, **kwargs: Any) -> Any:
        first: Any = None
        for sink in self._sinks:
            res = sink.on_turn_finished(**kwargs)
            if first is None and res is not None:
                first = res
        return first

    def on_state_read(self, **kwargs: Any) -> Any:
        first: Any = None
        for sink in self._sinks:
            res = sink.on_state_read(**kwargs)
            if first is None and res is not None:
                first = res
        return first

    def on_state_write(self, **kwargs: Any) -> Any:
        first: Any = None
        for sink in self._sinks:
            res = sink.on_state_write(**kwargs)
            if first is None and res is not None:
                first = res
        return first

    def on_ssh_attempt(self, **kwargs: Any) -> Any:
        first: Any = None
        for sink in self._sinks:
            res = sink.on_ssh_attempt(**kwargs)
            if first is None and res is not None:
                first = res
        return first

    def on_close_interrupted_tool_span(self, **kwargs: Any) -> bool:
        closed_any = False
        for sink in self._sinks:
            if sink.on_close_interrupted_tool_span(**kwargs):
                closed_any = True
        return closed_any


def make_journal_turn_event_sink(
    journal: JournalStore | None,
    *,
    clock_fn: Callable[[], datetime] | None = None,
) -> RoleTurnEventSink | None:
    """Wrap a U02 ``JournalStore`` in ``JournalStoreRoleTurnEventSink`` when present."""
    if journal is None:
        return None
    return JournalStoreRoleTurnEventSink(journal, clock_fn=clock_fn)


def compose_turn_event_sinks(*sinks: RoleTurnEventSink | None) -> RoleTurnEventSink | None:
    """Combine non-None turn sinks while flattening composites and deduplicating identical sinks/stores."""
    unique: list[RoleTurnEventSink] = []
    seen_ids: set[int] = set()
    seen_stores: dict[int, int] = {}

    def _add(item: RoleTurnEventSink | None) -> None:
        if item is None:
            return
        if isinstance(item, CompositeRoleTurnEventSink):
            for child in item._sinks:
                _add(child)
            return
        if isinstance(item, JournalStoreRoleTurnEventSink):
            store_key = id(item.store)
            if store_key in seen_stores:
                existing_idx = seen_stores[store_key]
                existing = unique[existing_idx]
                if (
                    isinstance(existing, JournalStoreRoleTurnEventSink)
                    and existing.clock_fn is None
                    and item.clock_fn is not None
                ):
                    unique[existing_idx] = item
                return
            seen_stores[store_key] = len(unique)
        obj_key = id(item)
        if obj_key in seen_ids:
            return
        seen_ids.add(obj_key)
        unique.append(item)

    for sink in sinks:
        _add(sink)
    if not unique:
        return None
    if len(unique) == 1:
        return unique[0]
    return CompositeRoleTurnEventSink(tuple(unique))


def emit_ssh_attempts_to_sink(
    turn_sink: RoleTurnEventSink | None,
    attempts: Sequence[Any],
    *,
    scope_kind: str = "session",
    scope_id: str,
    run_id: str | None = None,
    call_id: str | None = None,
    turn_id: str | None = None,
    ts: datetime | str | None = None,
    parent_context: TelemetryParentContext | None = None,
) -> list[dict[str, Any]]:
    """Normalize and forward every SSH connect attempt to ``turn_sink`` without creating tool calls."""
    normalized: list[dict[str, Any]] = []
    for raw in attempts:
        rec = normalize_ssh_attempt_record(raw)
        normalized.append(rec)
        if turn_sink is not None:
            turn_sink.on_ssh_attempt(
                scope_kind=scope_kind,
                scope_id=scope_id,
                attempt_no=rec["attempt_no"],
                outcome=rec["outcome"],
                duration_ns=rec["duration_ns"],
                terminates_retry=rec["terminates_retry"],
                error_code=rec["error_code"],
                run_id=run_id,
                call_id=call_id,
                turn_id=turn_id,
                ts=ts,
                parent_context=parent_context,
            )
    return normalized


def build_child_parent_context(
    parent_context: TelemetryParentContext | None,
    *,
    span_id: str | None = None,
    span_obj: Any = None,
) -> TelemetryParentContext | None:
    """Derive a child ``TelemetryParentContext`` without ever populating child event ``span_id``."""
    if parent_context is None:
        resolved_trace = getattr(span_obj, "trace_id", None) if span_obj is not None else None
        resolved_span = span_id or (
            getattr(span_obj, "span_id", None) if span_obj is not None else None
        )
        if (
            isinstance(resolved_trace, str)
            and is_otel_trace_id(resolved_trace)
            and isinstance(resolved_span, str)
            and is_otel_span_id(resolved_span)
        ):
            return TelemetryParentContext(
                request_id=f"req-{uuid4().hex[:16]}",
                trace_id=resolved_trace,
                trace_mode="otel_eval",
                root_span_id=resolved_span,
                parent_span_id=resolved_span,
                parent_span=span_obj,
            )
        return None

    # In local_client / eval_untraced modes, OTel span IDs and handles are strictly forbidden.
    if parent_context.trace_mode != "otel_eval":
        return parent_context

    candidate_span_id = span_id
    if candidate_span_id is None and span_obj is not None:
        raw_sid = getattr(span_obj, "span_id", None)
        if isinstance(raw_sid, str):
            candidate_span_id = raw_sid
    resolved_span_id = (
        candidate_span_id
        if isinstance(candidate_span_id, str) and is_otel_span_id(candidate_span_id)
        else parent_context.parent_span_id
    )
    resolved_span = span_obj if span_obj is not None else parent_context.parent_span
    return TelemetryParentContext(
        request_id=parent_context.request_id,
        trace_id=parent_context.trace_id,
        trace_mode=parent_context.trace_mode,
        root_span_id=parent_context.root_span_id or resolved_span_id,
        parent_span_id=resolved_span_id,
        parent_span=resolved_span,
    )


def role_scope_for_role(role: RoleName) -> Literal["work", "local", "add"]:
    if role == "orchestrator":
        return "work"
    if role == "local_agent":
        return "local"
    return "add"


__all__ = [
    "OBSERVABILITY_SCHEMA_VERSION",
    "PROCESS_INSTANCE_ID",
    "REPLAY_SENTINEL_DB_KEY",
    "CompositeRoleTurnEventSink",
    "HandleExecutionOutcome",
    "HandleTelemetryMeta",
    "InMemoryRoleTurnEventSink",
    "JournalStoreRoleTurnEventSink",
    "NormalizedRole",
    "ReplayHandleError",
    "ReplaySentinelCredentials",
    "ReplaySequenceExhaustedError",
    "ReplaySequenceFactory",
    "RoleTurnEventKind",
    "RoleTurnEventRecord",
    "RoleTurnEventSink",
    "SafeCoverageBounds",
    "SshAttemptOutcome",
    "SshAttemptRecord",
    "SshConnectAttempt",
    "StateWritePhase",
    "TelemetryParentContext",
    "ToolClass",
    "TraceMode",
    "build_child_parent_context",
    "build_safe_tool_input",
    "build_safe_tool_output",
    "build_validation_error_meta",
    "call_method_with_supported_kwargs",
    "call_with_supported_kwargs",
    "classify_tool_name",
    "collect_ssh_attempts",
    "collect_ssh_attempts_compat",
    "compose_turn_event_sinks",
    "emit_ssh_attempts_to_sink",
    "extract_parent_context_from_runtime",
    "extract_telemetry_meta_dict",
    "invoke_flexible_id_factory",
    "is_replay_propagating_exception",
    "is_replay_sentinel_credentials",
    "make_journal_turn_event_sink",
    "make_replay_sequence_factory",
    "mark_replay_propagating_exception",
    "normalize_role_name",
    "normalize_ssh_attempt_outcome",
    "normalize_ssh_attempt_record",
    "record_local_ssh_attempt",
    "role_scope_for_role",
    "safe_summary_sha256",
]

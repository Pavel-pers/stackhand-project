"""Event payload validators, wire/handle error schemas, and idempotency v2 fingerprinter."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

from stackhand.app._journal.models import (
    _PUBLIC_STREAM_KINDS,
    SUPPORTED_SCHEMA_VERSIONS,
    VALID_CLOCK_SOURCES,
    VALID_CLOSE_REASONS,
    VALID_DURATION_REASONS,
    VALID_ENVS,
    VALID_EVENT_KINDS,
    VALID_HANDLE_ERROR_CODES,
    VALID_INFRA_SUBCODES,
    VALID_PUBLIC_MESSAGE_KINDS,
    VALID_RATINGS,
    VALID_REQUEST_KINDS,
    VALID_ROLES,
    VALID_SCOPE_KINDS,
    VALID_SESSION_MODES,
    VALID_SPEAKERS,
    VALID_SSH_ATTEMPT_OUTCOMES,
    VALID_STATE_WRITE_PHASES,
    VALID_TRACE_MODES,
    JournalEventInput,
    JournalValidationError,
    _NormalizedEvent,
    _require_non_empty_str,
    _require_strict_bool,
    _require_strict_int,
    assert_no_secrets,
    canonical_json,
)
from stackhand.app.db import normalize_utc_timestamp
from stackhand.app.servers import validate_card_draft


def validate_observation_wire(obs: Mapping[str, Any]) -> dict[str, Any]:
    """Validate ``Observation.wire()`` per docs/canon/contracts/handles.md."""
    if not isinstance(obs, Mapping):
        raise JournalValidationError("Observation.wire() must be a JSON object.")

    keys = set(obs.keys())
    has_period = "period" in keys
    has_observed_at = "observed_at" in keys
    if has_period == has_observed_at:
        raise JournalValidationError(
            "Observation.wire() must include exactly one of 'period' or 'observed_at'."
        )
    expected_keys = {"data", "warnings", "truncated", "period" if has_period else "observed_at"}
    if keys != expected_keys:
        raise JournalValidationError(
            f"Observation.wire() keys must equal {sorted(expected_keys)}, got {sorted(keys)}."
        )

    data = obs["data"]
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        raise JournalValidationError("Observation.wire().data must be a list of JSON objects.")

    warnings = obs["warnings"]
    if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
        raise JournalValidationError("Observation.wire().warnings must be a list of strings.")

    truncated = _require_strict_bool(obs["truncated"], "Observation.wire().truncated")

    result: dict[str, Any] = {
        "data": data,
        "warnings": list(warnings),
        "truncated": truncated,
    }
    if has_period:
        period = obs["period"]
        if not isinstance(period, Mapping) or set(period.keys()) != {"start", "end"}:
            raise JournalValidationError("Observation.wire().period must have exact keys {'start', 'end'}.")
        normalize_utc_timestamp(period["start"])
        normalize_utc_timestamp(period["end"])
        result["period"] = {"start": period["start"], "end": period["end"]}
    else:
        observed_at = obs["observed_at"]
        normalize_utc_timestamp(observed_at)
        result["observed_at"] = observed_at
    return result


def validate_handle_error(err: Mapping[str, Any]) -> dict[str, Any]:
    """Validate ``HandleError`` per docs/canon/contracts/handles.md."""
    if not isinstance(err, Mapping):
        raise JournalValidationError("HandleError must be a JSON object.")
    code = err.get("code")
    if code not in VALID_HANDLE_ERROR_CODES:
        raise JournalValidationError(f"Unsupported HandleError.code {code!r}.")
    comment = _require_non_empty_str(err.get("comment"), "HandleError.comment")
    example = _require_non_empty_str(err.get("example"), "HandleError.example")

    if code == "infra":
        if set(err.keys()) != {"code", "subcode", "comment", "example"}:
            raise JournalValidationError(
                "HandleError with code='infra' must have exact keys {'code', 'subcode', 'comment', 'example'}."
            )
        subcode = err.get("subcode")
        if subcode not in VALID_INFRA_SUBCODES:
            raise JournalValidationError(f"Unsupported HandleError.subcode {subcode!r}.")
        return {"code": code, "subcode": subcode, "comment": comment, "example": example}

    if set(err.keys()) != {"code", "comment", "example"}:
        raise JournalValidationError(
            "Non-infra HandleError must have exact keys {'code', 'comment', 'example'} (no 'subcode')."
        )
    return {"code": code, "comment": comment, "example": example}


def _compute_v1_compat_hash(norm: _NormalizedEvent, *, effective_ts: str) -> str:
    payload_copy = dict(norm.payload)
    if norm.kind == "tool.finished":
        if norm.explicit_trace_id is not None:
            payload_copy.setdefault("trace_id", norm.explicit_trace_id)
        if norm.explicit_span_id is not None:
            payload_copy.setdefault("span_id", norm.explicit_span_id)
    v1_obj = {
        "schema_version": norm.schema_version,
        "env": norm.env,
        "series_id": norm.series_id,
        "scope_kind": norm.scope_kind,
        "scope_id": norm.scope_id,
        "ts": effective_ts,
        "kind": norm.kind,
        "session_id": norm.session_id,
        "operation_id": norm.operation_id,
        "server_id": norm.server_id,
        "role": norm.role,
        "turn_id": norm.turn_id,
        "run_id": norm.run_id,
        "call_id": norm.call_id,
        "parent_call_id": norm.parent_call_id,
        "model_call_id": norm.model_call_id,
        "attempt_no": norm.attempt_no,
        "message_id": norm.message_id,
        "is_fixture": norm.is_fixture,
        "fixture_ref": norm.fixture_ref,
        "trace_id": norm.explicit_trace_id,
        "span_id": norm.explicit_span_id,
        "payload": payload_copy,
    }
    return hashlib.sha256(canonical_json(v1_obj).encode("utf-8")).hexdigest()


def _validate_and_normalize_event(
    event: JournalEventInput,
    *,
    default_env: str,
    default_series_id: str | None = None,
) -> _NormalizedEvent:
    event_id = _require_non_empty_str(event.event_id, "event_id")
    if event.schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        raise JournalValidationError(f"Unsupported schema_version {event.schema_version!r}.")
    env = event.env if event.env is not None else default_env
    if env not in VALID_ENVS:
        raise JournalValidationError(f"Unsupported env {env!r}; expected one of {sorted(VALID_ENVS)}.")
    raw_series = event.series_id if event.series_id is not None else default_series_id
    series_id = _require_non_empty_str(raw_series, "series_id") if raw_series is not None else None
    if event.scope_kind not in VALID_SCOPE_KINDS:
        raise JournalValidationError(f"Unsupported scope_kind {event.scope_kind!r}.")
    scope_id = _require_non_empty_str(event.scope_id, "scope_id")
    if event.kind not in VALID_EVENT_KINDS:
        raise JournalValidationError(f"Unsupported event kind {event.kind!r}.")
    if not isinstance(event.payload, Mapping):
        raise JournalValidationError("payload must be a mapping.")
    if not isinstance(event.is_fixture, bool):
        raise JournalValidationError("is_fixture must be a boolean.")
    if event.role is not None and event.role not in VALID_ROLES:
        raise JournalValidationError(f"Unsupported role {event.role!r}.")
    if event.attempt_no is not None:
        min_attempt = 0 if event.kind == "ssh.attempt" else 1
        _require_strict_int(event.attempt_no, "attempt_no", minimum=min_attempt)
    if event.trace_mode is not None and event.trace_mode not in VALID_TRACE_MODES:
        raise JournalValidationError(f"Unsupported trace_mode {event.trace_mode!r}.")
    if event.clock_source is not None and event.clock_source not in VALID_CLOCK_SOURCES:
        raise JournalValidationError(f"Unsupported clock_source {event.clock_source!r}.")
    if event.duration_ns is not None:
        _require_strict_int(event.duration_ns, "duration_ns", minimum=0)
    if event.duration_reason is not None and event.duration_reason not in VALID_DURATION_REASONS:
        raise JournalValidationError(f"Unsupported duration_reason {event.duration_reason!r}.")
    if event.sli_excluded is not None and not isinstance(event.sli_excluded, bool):
        raise JournalValidationError("sli_excluded must be a boolean or None.")

    ts_explicit = event.ts is not None
    try:
        ts_utc = normalize_utc_timestamp(event.ts)
    except ValueError as exc:
        raise JournalValidationError(str(exc)) from exc

    clock_source: str = (
        event.clock_source
        if event.clock_source is not None
        else ("explicit_utc" if ts_explicit else "wall_utc")
    )

    # Deep copy payload via dict conversion & check for secrets BEFORE any JSON serialization.
    payload = dict(event.payload)
    assert_no_secrets(payload)

    session_id = event.session_id
    operation_id = event.operation_id
    server_id = event.server_id
    role = event.role
    turn_id = event.turn_id
    run_id = event.run_id
    call_id = event.call_id
    parent_call_id = event.parent_call_id
    model_call_id = event.model_call_id
    attempt_no = event.attempt_no
    message_id = event.message_id
    is_fixture = event.is_fixture
    fixture_ref = event.fixture_ref
    trace_id = event.trace_id
    span_id = event.span_id
    request_id = event.request_id
    parent_span_id = event.parent_span_id
    trace_mode = event.trace_mode
    duration_ns = event.duration_ns
    duration_reason = event.duration_reason
    sli_excluded = bool(event.sli_excluded) if event.sli_excluded is not None else False

    if event.scope_kind == "session":
        if session_id is None:
            session_id = scope_id
        elif session_id != scope_id:
            raise JournalValidationError("session_id must equal scope_id for session scope.")
    else:
        if operation_id is None:
            operation_id = scope_id
        elif operation_id != scope_id:
            raise JournalValidationError("operation_id must equal scope_id for operation scope.")

    # Family-specific validation (NOTE: do NOT enrich tool.finished with auto trace/span before hashing!)
    kind = event.kind
    if kind == "session.opened":
        if event.scope_kind != "session":
            raise JournalValidationError("session.opened requires scope_kind='session'.")
        mode = payload.get("mode")
        if mode not in VALID_SESSION_MODES:
            raise JournalValidationError(f"session.opened mode must be in {sorted(VALID_SESSION_MODES)}.")
        payload_op_id = payload.get("operation_id")
        if payload_op_id is not None:
            _require_non_empty_str(payload_op_id, "payload.operation_id")
            if operation_id is not None and operation_id != payload_op_id:
                raise JournalValidationError("Envelope operation_id and payload.operation_id disagree.")
            operation_id = payload_op_id
        elif operation_id is not None:
            payload["operation_id"] = operation_id

    elif kind == "session.closed":
        if event.scope_kind != "session":
            raise JournalValidationError("session.closed requires scope_kind='session'.")
        reason = payload.get("reason")
        if reason not in VALID_CLOSE_REASONS:
            raise JournalValidationError(f"Unsupported session.closed reason {reason!r}.")
        if payload.get("session_duration_ns") is not None:
            sd_ns = _require_strict_int(payload["session_duration_ns"], "session.closed.session_duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = sd_ns
        if payload.get("session_duration_reason") is not None:
            sd_reason = _require_non_empty_str(
                payload["session_duration_reason"], "session.closed.session_duration_reason"
            )
            if sd_reason not in VALID_DURATION_REASONS:
                raise JournalValidationError(f"Unsupported session_duration_reason {sd_reason!r}.")
            if duration_reason is None:
                duration_reason = sd_reason

    elif kind == "message":
        if event.scope_kind != "session":
            raise JournalValidationError("message requires scope_kind='session'.")
        pub_kind = payload.get("public_kind", "message")
        if pub_kind not in VALID_PUBLIC_MESSAGE_KINDS:
            raise JournalValidationError(f"Unsupported message public_kind {pub_kind!r}.")
        payload["public_kind"] = pub_kind
        if pub_kind == "message":
            mid = _require_non_empty_str(payload.get("message_id") or message_id, "message_id")
            if message_id is not None and message_id != mid:
                raise JournalValidationError("Envelope message_id and payload.message_id disagree.")
            message_id = mid
            payload["message_id"] = mid
            if payload.get("speaker") not in VALID_SPEAKERS:
                raise JournalValidationError(f"Unsupported speaker {payload.get('speaker')!r}.")
            if not isinstance(payload.get("text"), str):
                raise JournalValidationError("message payload.text must be a string.")
        elif pub_kind == "question":
            _require_non_empty_str(payload.get("wait_id"), "question.wait_id")
            _require_non_empty_str(payload.get("text"), "question.text")
            options = payload.get("options", [])
            if not isinstance(options, list) or not all(isinstance(opt, str) for opt in options):
                raise JournalValidationError("question.options must be a list of strings.")
            payload["options"] = options
        elif pub_kind == "card":
            _require_non_empty_str(payload.get("wait_id"), "card.wait_id")
            _require_strict_int(payload.get("revision"), "card.revision", minimum=1)
            _require_non_empty_str(payload.get("consent_text"), "card.consent_text")
            card_draft = validate_card_draft(
                {
                    "server_name": payload.get("server_name"),
                    "short_desc": payload.get("short_desc"),
                    "tags": payload.get("tags"),
                    "tags_short_desc": payload.get("tags_short_desc"),
                }
            )
            payload.update(card_draft.to_public_dict())

    elif kind == "status":
        if event.scope_kind != "session":
            raise JournalValidationError("status requires scope_kind='session'.")
        _require_non_empty_str(payload.get("text"), "status.text")
        _require_strict_bool(payload.get("can_stop"), "status.can_stop")

    elif kind == "feedback":
        if event.scope_kind != "session":
            raise JournalValidationError("feedback requires scope_kind='session'.")
        mid = _require_non_empty_str(payload.get("message_id") or message_id, "feedback.message_id")
        if message_id is not None and message_id != mid:
            raise JournalValidationError("Envelope message_id and payload.message_id disagree.")
        message_id = mid
        payload["message_id"] = mid
        if payload.get("rating") not in VALID_RATINGS:
            raise JournalValidationError(f"feedback.rating must be in {sorted(VALID_RATINGS)}.")
        if payload.get("comment") is not None and not isinstance(payload["comment"], str):
            raise JournalValidationError("feedback.comment must be a string or None.")

    elif kind == "model.preflight":
        model_call_id = _require_non_empty_str(model_call_id, "model_call_id")
        if attempt_no is not None:
            raise JournalValidationError("model.preflight must not have attempt_no.")
        sent = _require_strict_bool(payload.get("sent"), "model.preflight.sent")
        if not sent:
            _require_non_empty_str(payload.get("reason"), "model.preflight.reason")
            attempts_sent = payload.get("attempts_sent", 0)
            _require_strict_int(attempts_sent, "model.preflight.attempts_sent", minimum=0)
            payload["attempts_sent"] = attempts_sent
        if payload.get("input_tokens") is not None:
            _require_strict_int(payload["input_tokens"], "model.preflight.input_tokens", minimum=0)

    elif kind == "model.started":
        model_call_id = _require_non_empty_str(model_call_id, "model_call_id")
        attempt_no = _require_strict_int(attempt_no, "attempt_no", minimum=1)
        if role is None:
            raise JournalValidationError("model.started requires role.")
        turn_id = _require_non_empty_str(turn_id, "turn_id")
        payload.setdefault("attempt_no", attempt_no)
        if payload["attempt_no"] != attempt_no:
            raise JournalValidationError("Envelope attempt_no and payload.attempt_no disagree.")
        payload.setdefault("is_fixture", is_fixture)
        if fixture_ref is not None:
            payload.setdefault("fixture_ref", fixture_ref)

    elif kind == "model.finished":
        model_call_id = _require_non_empty_str(model_call_id, "model_call_id")
        attempt_no = _require_strict_int(attempt_no, "attempt_no", minimum=1)
        if role is None:
            raise JournalValidationError("model.finished requires role.")
        turn_id = _require_non_empty_str(turn_id, "turn_id")
        status = _require_non_empty_str(payload.get("status"), "model.finished.status")
        if "elapsed_ns" in payload and payload["elapsed_ns"] is not None:
            elapsed = _require_strict_int(payload["elapsed_ns"], "model.finished.elapsed_ns", minimum=0)
            if duration_ns is None:
                duration_ns = elapsed
        payload.setdefault("attempt_no", attempt_no)
        if payload["attempt_no"] != attempt_no:
            raise JournalValidationError("Envelope attempt_no and payload.attempt_no disagree.")
        payload.setdefault("is_fixture", is_fixture)
        if fixture_ref is not None:
            payload.setdefault("fixture_ref", fixture_ref)
        if status == "ok":
            if "expected_tool" in payload and payload["expected_tool"] is not None:
                _require_strict_bool(payload["expected_tool"], "model.finished.expected_tool")
            if "format_valid" in payload and payload["format_valid"] is not None:
                _require_strict_bool(payload["format_valid"], "model.finished.format_valid")
        else:
            # Transport/protocol failure without model reply must not carry reply or format_valid.
            if payload.get("output") is not None:
                raise JournalValidationError("Non-ok model.finished must have output=None.")
            if payload.get("thinking") is not None:
                raise JournalValidationError("Non-ok model.finished must have thinking=None.")
            if payload.get("format_valid") is not None:
                raise JournalValidationError("Non-ok model.finished must have format_valid=None.")

    elif kind == "tool.started":
        call_id = _require_non_empty_str(call_id, "call_id")
        _require_non_empty_str(payload.get("name"), "tool.started.name")
        if not isinstance(payload.get("args"), Mapping):
            raise JournalValidationError("tool.started.args must be a JSON object.")

    elif kind == "tool.rejected":
        _require_non_empty_str(payload.get("reason"), "tool.rejected.reason")
        executed = _require_strict_bool(payload.get("executed", False), "tool.rejected.executed")
        if executed is not False:
            raise JournalValidationError("tool.rejected must have executed=False.")
        payload["executed"] = False
        _require_strict_bool(payload.get("format_valid"), "tool.rejected.format_valid")
        if payload.get("fmt_json") is not None:
            _require_strict_bool(payload["fmt_json"], "tool.rejected.fmt_json")
        if payload.get("fmt_schema") is not None:
            _require_strict_bool(payload["fmt_schema"], "tool.rejected.fmt_schema")

    elif kind == "tool.finished":
        call_id = _require_non_empty_str(call_id, "call_id")
        tool_name = _require_non_empty_str(payload.get("name"), "tool.finished.name")
        if not isinstance(payload.get("args"), Mapping):
            raise JournalValidationError("tool.finished.args must be a JSON object.")
        outcome = payload.get("outcome")
        if outcome not in ("ok", "error"):
            raise JournalValidationError("tool.finished.outcome must be 'ok' or 'error'.")
        executed = _require_strict_bool(payload.get("executed", True), "tool.finished.executed")
        if executed is not True:
            raise JournalValidationError("tool.finished must have executed=True.")
        payload["executed"] = True
        if outcome == "ok":
            if "result" not in payload or not isinstance(payload["result"], Mapping):
                raise JournalValidationError("tool.finished(outcome='ok') requires object payload.result.")
            if "." in tool_name:
                payload["result"] = validate_observation_wire(payload["result"])
        else:
            if "error" not in payload or not isinstance(payload["error"], Mapping):
                raise JournalValidationError("tool.finished(outcome='error') requires object payload.error.")
            payload["error"] = validate_handle_error(payload["error"])
        payload.setdefault("is_fixture", is_fixture)
        if fixture_ref is not None:
            payload.setdefault("fixture_ref", fixture_ref)
        if payload.get("duration_ns") is not None:
            td = _require_strict_int(payload["duration_ns"], "tool.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = td

    elif kind == "agent.started":
        if event.scope_kind != "session":
            raise JournalValidationError("agent.started requires scope_kind='session'.")
        run_id = _require_non_empty_str(run_id, "run_id")
        parent_call_id = _require_non_empty_str(parent_call_id, "parent_call_id")
        server_id = _require_non_empty_str(server_id or payload.get("server_id"), "server_id")
        payload["server_id"] = server_id
        _require_non_empty_str(payload.get("task"), "agent.started.task")
        if role is None:
            role = "local"

    elif kind == "agent.finished":
        if event.scope_kind != "session":
            raise JournalValidationError("agent.finished requires scope_kind='session'.")
        run_id = _require_non_empty_str(run_id, "run_id")
        parent_call_id = _require_non_empty_str(parent_call_id, "parent_call_id")
        if "result" not in payload and "outcome" not in payload:
            raise JournalValidationError("agent.finished requires payload.result or payload.outcome.")
        if role is None:
            role = "local"
        if payload.get("duration_ns") is not None:
            ad = _require_strict_int(payload["duration_ns"], "agent.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = ad

    elif kind == "add.step":
        _require_non_empty_str(payload.get("step"), "add.step.step")
        _require_non_empty_str(payload.get("outcome"), "add.step.outcome")

    elif kind == "server.deleted":
        if event.scope_kind != "operation":
            raise JournalValidationError("server.deleted requires scope_kind='operation'.")
        sid = _require_non_empty_str(server_id or payload.get("server_id"), "server.deleted.server_id")
        if server_id is not None and server_id != sid:
            raise JournalValidationError("Envelope server_id and payload.server_id disagree.")
        server_id = sid
        payload["server_id"] = sid
        _require_non_empty_str(payload.get("server_name"), "server.deleted.server_name")
        _require_strict_bool(payload.get("host_reachable"), "server.deleted.host_reachable")
        _require_non_empty_str(payload.get("cleanup_outcome"), "server.deleted.cleanup_outcome")
        residual = payload.get("residual", [])
        if not isinstance(residual, list) or not all(isinstance(r, str) for r in residual):
            raise JournalValidationError("server.deleted.residual must be a list of strings.")
        payload["residual"] = residual
        if payload.get("warning") is not None and not isinstance(payload["warning"], str):
            raise JournalValidationError("server.deleted.warning must be a string or None.")

    elif kind == "system.error":
        _require_non_empty_str(payload.get("step"), "system.error.step")
        detail = payload.get("detail") if payload.get("detail") is not None else payload.get("cause")
        _require_non_empty_str(detail, "system.error.detail")
        payload["detail"] = detail

    elif kind == "request.started":
        req_id = _require_non_empty_str(payload.get("request_id") or request_id, "request.started.request_id")
        if request_id is not None and request_id != req_id:
            raise JournalValidationError("Envelope request_id and payload.request_id disagree.")
        request_id = req_id
        payload["request_id"] = req_id
        req_kind = payload.get("request_kind")
        if req_kind not in VALID_REQUEST_KINDS:
            raise JournalValidationError(f"Unsupported request_kind {req_kind!r}.")
        p_tmode = payload.get("trace_mode") or trace_mode
        if p_tmode not in VALID_TRACE_MODES:
            raise JournalValidationError(f"Unsupported request.started.trace_mode {p_tmode!r}.")
        trace_mode = p_tmode
        payload["trace_mode"] = p_tmode
        if payload.get("repeat_no") is not None:
            _require_strict_int(payload["repeat_no"], "request.started.repeat_no", minimum=1)
        if payload.get("started_mono_ns") is not None:
            _require_strict_int(payload["started_mono_ns"], "request.started.started_mono_ns", minimum=0)
        if "sli_excluded" in payload and payload["sli_excluded"] is not None:
            sli_excluded = _require_strict_bool(payload["sli_excluded"], "request.started.sli_excluded")

    elif kind == "request.finished":
        req_id = _require_non_empty_str(payload.get("request_id") or request_id, "request.finished.request_id")
        if request_id is not None and request_id != req_id:
            raise JournalValidationError("Envelope request_id and payload.request_id disagree.")
        request_id = req_id
        payload["request_id"] = req_id
        _require_non_empty_str(payload.get("outcome"), "request.finished.outcome")
        if payload.get("close_reason") is not None and payload["close_reason"] not in VALID_CLOSE_REASONS:
            raise JournalValidationError(f"Unsupported request.finished.close_reason {payload['close_reason']!r}.")
        if payload.get("duration_ns") is not None:
            d_ns = _require_strict_int(payload["duration_ns"], "request.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = d_ns
        if payload.get("duration_reason") is not None:
            dr = _require_non_empty_str(payload["duration_reason"], "request.finished.duration_reason")
            if dr not in VALID_DURATION_REASONS:
                raise JournalValidationError(f"Unsupported duration_reason {dr!r}.")
            if duration_reason is None:
                duration_reason = dr
        if payload.get("wait_ns") is not None:
            _require_strict_int(payload["wait_ns"], "request.finished.wait_ns", minimum=0)
        if payload.get("wait_reason") is not None and payload["wait_reason"] not in VALID_DURATION_REASONS:
            raise JournalValidationError(f"Unsupported wait_reason {payload['wait_reason']!r}.")

    elif kind == "turn.started":
        t_role = role or payload.get("role")
        if t_role not in VALID_ROLES:
            raise JournalValidationError(f"turn.started requires valid role, got {t_role!r}.")
        role = str(t_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "turn.started.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "turn.started.run_id")
        if payload.get("parent_call_id") is not None and parent_call_id is None:
            parent_call_id = _require_non_empty_str(payload["parent_call_id"], "turn.started.parent_call_id")
        if payload.get("server_id") is not None and server_id is None:
            server_id = _require_non_empty_str(payload["server_id"], "turn.started.server_id")
        if payload.get("started_mono_ns") is not None:
            _require_strict_int(payload["started_mono_ns"], "turn.started.started_mono_ns", minimum=0)

    elif kind == "turn.finished":
        t_role = role or payload.get("role")
        if t_role not in VALID_ROLES:
            raise JournalValidationError(f"turn.finished requires valid role, got {t_role!r}.")
        role = str(t_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "turn.finished.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        _require_non_empty_str(payload.get("outcome"), "turn.finished.outcome")
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "turn.finished.run_id")
        if payload.get("parent_call_id") is not None and parent_call_id is None:
            parent_call_id = _require_non_empty_str(payload["parent_call_id"], "turn.finished.parent_call_id")
        if payload.get("server_id") is not None and server_id is None:
            server_id = _require_non_empty_str(payload["server_id"], "turn.finished.server_id")
        if payload.get("model_call_id") is not None and model_call_id is None:
            model_call_id = _require_non_empty_str(payload["model_call_id"], "turn.finished.model_call_id")
        if payload.get("call_id") is not None and call_id is None:
            call_id = _require_non_empty_str(payload["call_id"], "turn.finished.call_id")
        if payload.get("duration_ns") is not None:
            td_ns = _require_strict_int(payload["duration_ns"], "turn.finished.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = td_ns
        if payload.get("duration_reason") is not None:
            td_reason = _require_non_empty_str(payload["duration_reason"], "turn.finished.duration_reason")
            if td_reason not in VALID_DURATION_REASONS:
                raise JournalValidationError(f"Unsupported duration_reason {td_reason!r}.")
            if duration_reason is None:
                duration_reason = td_reason

    elif kind == "state.read":
        _require_non_empty_str(payload.get("scope"), "state.read.scope")
        s_role = role or payload.get("role")
        if s_role not in VALID_ROLES:
            raise JournalValidationError(f"state.read requires valid role, got {s_role!r}.")
        role = str(s_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "state.read.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        _require_non_empty_str(payload.get("field_name"), "state.read.field_name")
        _require_non_empty_str(payload.get("source"), "state.read.source")
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "state.read.run_id")

    elif kind == "state.write":
        _require_non_empty_str(payload.get("scope"), "state.write.scope")
        s_role = role or payload.get("role")
        if s_role not in VALID_ROLES:
            raise JournalValidationError(f"state.write requires valid role, got {s_role!r}.")
        role = str(s_role)
        payload["role"] = role
        t_id = _require_non_empty_str(turn_id or payload.get("turn_id"), "state.write.turn_id")
        turn_id = t_id
        payload["turn_id"] = t_id
        if payload.get("phase") not in VALID_STATE_WRITE_PHASES:
            raise JournalValidationError(
                f"state.write.phase must be one of {sorted(VALID_STATE_WRITE_PHASES)}."
            )
        _require_non_empty_str(payload.get("field_name"), "state.write.field_name")
        if payload.get("run_id") is not None and run_id is None:
            run_id = _require_non_empty_str(payload["run_id"], "state.write.run_id")
        if payload.get("call_id") is not None and call_id is None:
            call_id = _require_non_empty_str(payload["call_id"], "state.write.call_id")

    elif kind == "ssh.attempt":
        a_no = attempt_no if attempt_no is not None else payload.get("attempt_no")
        attempt_no = _require_strict_int(a_no, "ssh.attempt.attempt_no", minimum=0)
        payload["attempt_no"] = attempt_no
        if payload.get("outcome") not in VALID_SSH_ATTEMPT_OUTCOMES:
            raise JournalValidationError(
                f"ssh.attempt.outcome must be one of {sorted(VALID_SSH_ATTEMPT_OUTCOMES)}."
            )
        if payload.get("duration_ns") is not None:
            sd = _require_strict_int(payload["duration_ns"], "ssh.attempt.duration_ns", minimum=0)
            if duration_ns is None:
                duration_ns = sd
        term = payload.get("terminates_retry", False)
        _require_strict_bool(term, "ssh.attempt.terminates_retry")
        payload["terminates_retry"] = term

    try:
        payload_json = canonical_json(payload)
    except (TypeError, ValueError) as exc:
        raise JournalValidationError("Journal event payload must be JSON-serializable.") from exc

    # Idempotency v2 fingerprint (01.2):
    # Computed BEFORE telemetry span open and BEFORE tool.finished auto trace_id/span_id enrichment.
    # Excludes automatic IDs (request_id, auto trace_id/span_id/parent_span_id, trace_mode, observed_at_utc).
    # Explicitly distinguishes caller-provided normalized `ts` vs absent `ts`.
    payload_for_hash = dict(payload)
    if kind == "tool.finished" and event.trace_id is None and event.span_id is None:
        payload_for_hash.pop("trace_id", None)
        payload_for_hash.pop("span_id", None)

    fingerprint_v2_obj = {
        "fingerprint_version": 2,
        "schema_version": event.schema_version,
        "env": env,
        "series_id": series_id,
        "scope_kind": event.scope_kind,
        "scope_id": scope_id,
        "ts_explicit": ts_explicit,
        "ts": ts_utc if ts_explicit else None,
        "kind": kind,
        "session_id": session_id,
        "operation_id": operation_id,
        "server_id": server_id,
        "role": role,
        "turn_id": turn_id,
        "run_id": run_id,
        "call_id": call_id,
        "parent_call_id": parent_call_id,
        "model_call_id": model_call_id,
        "attempt_no": attempt_no,
        "message_id": message_id,
        "is_fixture": is_fixture,
        "fixture_ref": fixture_ref,
        "explicit_trace_id": event.trace_id,
        "explicit_span_id": event.span_id,
        "payload": payload_for_hash,
    }
    content_hash = hashlib.sha256(canonical_json(fingerprint_v2_obj).encode("utf-8")).hexdigest()

    is_public = event.scope_kind == "session" and kind in _PUBLIC_STREAM_KINDS

    return _NormalizedEvent(
        event_id=event_id,
        schema_version=event.schema_version,
        env=env,
        series_id=series_id,
        scope_kind=event.scope_kind,
        scope_id=scope_id,
        ts=ts_utc,
        ts_explicit=ts_explicit,
        clock_source=clock_source,
        kind=kind,
        is_public=is_public,
        session_id=session_id,
        operation_id=operation_id,
        server_id=server_id,
        role=role,
        turn_id=turn_id,
        run_id=run_id,
        call_id=call_id,
        parent_call_id=parent_call_id,
        model_call_id=model_call_id,
        attempt_no=attempt_no,
        message_id=message_id,
        is_fixture=is_fixture,
        fixture_ref=fixture_ref,
        trace_id=trace_id,
        span_id=span_id,
        request_id=request_id,
        parent_span_id=parent_span_id,
        trace_mode=trace_mode,
        duration_ns=duration_ns,
        duration_reason=duration_reason,
        sli_excluded=sli_excluded,
        payload=payload,
        payload_json=payload_json,
        content_hash=content_hash,
        content_hash_version=2,
        explicit_trace_id=event.trace_id,
        explicit_span_id=event.span_id,
    )


__all__ = [
    "_compute_v1_compat_hash",
    "_validate_and_normalize_event",
    "validate_handle_error",
    "validate_observation_wire",
]

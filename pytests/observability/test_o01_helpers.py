"""Phase O-01 comprehensive unit tests for ``stackhand.observability`` shared helpers.

Covers all 6 O-01/O-02/O-03 helper invariants:
1. Client-mode import firewall (02b, 03a, O-01-T06)
2. Safe JSON log filter, Uvicorn adapter, and Pydantic strictness (01b, 01.5, O-01-T07, O-01-T08)
3. OpenInference eval-only attribute adapter (02b, 03a, O-02-T08, O-03-T12)
4. RFC 6901 JSON Pointer evidence resolver (03d, O-03-T12)
5. Arize Phoenix span fetcher & span-tree parity verifier (01c, 01.7, 05.7, O-01-T04, O-01-T08)
6. Fail-closed TTFT HTTP header correlation & parser (02.6, 02e, O-02-T09)
"""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr, ValidationError

import stackhand.observability as obs
from stackhand.observability.contracts import (
    OBSERVABILITY_SCHEMA_VERSION,
    TTFT_CANONICAL_CLOCK,
    TTFT_CANONICAL_MEASURER,
    TTFT_HEADER_ATTEMPT_ID,
    TTFT_HEADER_CLOCK,
    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS,
    TTFT_HEADER_MEASURER,
    TTFT_HEADER_START_MONOTONIC_NS,
    ReplaySentinelCredentials,
    SpanTriple,
    SshAttemptRecord,
    TelemetryParentContext,
    TraceGap,
    TraceLookupReport,
    is_local_trace_id,
    is_otel_span_id,
    is_otel_trace_id,
    is_replay_sentinel_credentials,
    is_safe_technical_id,
    is_valid_trace_id,
    make_local_trace_id,
    normalize_role_name,
)
from stackhand.observability.openinference import (
    build_chain_or_agent_span_attributes,
    build_llm_span_attributes,
    build_safe_io_attributes,
    build_token_count_attributes,
    build_tool_span_attributes,
)
from stackhand.observability.phoenix import (
    PhoenixFetchResult,
    build_phoenix_trace_url,
    fetch_phoenix_trace_spans,
    normalize_phoenix_span,
    resolve_phoenix_project_node_id,
    verify_phoenix_span_exists,
    verify_span_tree,
)
from stackhand.observability.pointer import (
    MISSING,
    build_json_pointer,
    resolve_evidence_pointer,
    strict_json_equal,
    verify_evidence_value,
)
from stackhand.observability.safe_log import (
    FORBIDDEN_EXPORT_KEYS,
    LOG_SCHEMA_VERSION,
    SAFE_LOG_EXTRA_ATTR,
    SafeJsonLogEntry,
    SafeJsonLoggingFilter,
    SafeJsonPassthroughFormatter,
    SafeLogRecord,
    SafeSpanAttributes,
    build_rejected_log_record,
    contains_secret_or_forbidden_material,
    emit_safe_log,
    has_auth_scheme_secret,
    validate_span_event_attributes,
    validate_span_name,
)
from stackhand.observability.ttft import (
    build_ttft_request_headers,
    make_attempt_correlation_id,
    parse_ttft_response_headers,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXED_UTC = "2026-12-18T17:30:00.123456Z"
TRACE_HEX = "a" * 32
FOREIGN_TRACE_HEX = "b" * 32


def _span_hex(index: int) -> str:
    return f"{index:016x}"


# ===========================================================================
# 1. Client-Mode Import Firewall & Contracts (02b, 03a, O-01-T06)
# ===========================================================================


class TestClientImportFirewallAndContracts:
    def test_client_imports_never_load_openinference_or_phoenix(self) -> None:
        """Clean subprocess importing client-safe modules has ZERO openinference/phoenix in sys.modules."""
        code = (
            "import sys\n"
            "import stackhand.observability\n"
            "import stackhand.observability.contracts\n"
            "import stackhand.observability.redaction\n"
            "import stackhand.observability.safe_log\n"
            "import stackhand.observability.pointer\n"
            "import stackhand.observability.ttft\n"
            "bad = [m for m in sys.modules if m == 'openinference' or m.startswith('openinference.') "
            "or m == 'phoenix' or m.startswith('phoenix.') "
            "or m == 'opentelemetry' or m.startswith('opentelemetry.')]\n"
            "assert not bad, f'Forbidden modules imported in client path: {bad}'\n"
            "print('OK')\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT)
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15.0,
        )
        assert proc.returncode == 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
        assert proc.stdout.strip() == "OK"

    def test_openinference_helpers_forbid_client_env_without_loading_openinference(self) -> None:
        """Calling openinference.* with env='client' raises ValueError before even importing openinference."""
        code = (
            "import sys\n"
            "from stackhand.observability import openinference as oi_mod\n"
            "calls = [\n"
            "    lambda: oi_mod.build_token_count_attributes(10, 5, env='client'),\n"
            "    lambda: oi_mod.build_safe_io_attributes(env='client', safe_input={'a': 1}),\n"
            "    lambda: oi_mod.build_llm_span_attributes(env='client', model_name='qwen3'),\n"
            "    lambda: oi_mod.build_tool_span_attributes(env='client', tool_name='host.volumes_usage'),\n"
            "    lambda: oi_mod.build_chain_or_agent_span_attributes(env='client', span_kind='CHAIN'),\n"
            "]\n"
            "for fn in calls:\n"
            "    try:\n"
            "        fn()\n"
            "    except ValueError:\n"
            "        pass\n"
            "    else:\n"
            "        raise AssertionError('Expected ValueError for env=client')\n"
            "bad = [m for m in sys.modules if m == 'openinference' or m.startswith('openinference.')]\n"
            "assert not bad, f'openinference leaked into sys.modules on client rejection: {bad}'\n"
            "print('OK')\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT)
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15.0,
        )
        assert proc.returncode == 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
        assert proc.stdout.strip() == "OK"

    def test_contracts_ids_roles_and_value_objects(self) -> None:
        assert OBSERVABILITY_SCHEMA_VERSION == 2
        assert obs.OBSERVABILITY_SCHEMA_VERSION == 2
        assert normalize_role_name("local_agent") == "local"
        assert normalize_role_name("local") == "local"
        assert normalize_role_name("orchestrator") == "orchestrator"
        assert normalize_role_name("inspector") == "inspector"
        assert normalize_role_name("curator") == "curator"
        with pytest.raises(ValueError):
            normalize_role_name("unknown_role")

        local_tid = make_local_trace_id()
        assert is_local_trace_id(local_tid)
        assert is_valid_trace_id(local_tid, "local_client")
        assert is_valid_trace_id(local_tid, "eval_untraced")
        assert not is_valid_trace_id(local_tid, "otel_eval")

        assert is_otel_trace_id(TRACE_HEX)
        assert not is_otel_trace_id("0" * 32)
        assert not is_otel_trace_id("A" * 32)
        assert is_otel_span_id(_span_hex(1))
        assert not is_otel_span_id("0" * 16)
        assert is_valid_trace_id(TRACE_HEX, "otel_eval")
        assert not is_valid_trace_id(TRACE_HEX, "local_client")

        assert is_safe_technical_id("req-1234_ab")
        assert not is_safe_technical_id("10.0.1.11")
        assert not is_safe_technical_id("2001:db8::1")
        assert not is_safe_technical_id("has space")
        assert not is_safe_technical_id("line\nbreak")

        # TelemetryParentContext enforces mode/span boundaries
        ctx_eval = TelemetryParentContext(
            request_id="req-1",
            trace_id=TRACE_HEX,
            trace_mode="otel_eval",
            root_span_id=_span_hex(1),
            parent_span_id=_span_hex(2),
        )
        assert ctx_eval.root_span_id == _span_hex(1)

        ctx_client = TelemetryParentContext(
            request_id="req-2",
            trace_id=local_tid,
            trace_mode="local_client",
        )
        assert ctx_client.root_span_id is None

        with pytest.raises(ValueError):
            TelemetryParentContext(
                request_id="req-3",
                trace_id=local_tid,
                trace_mode="local_client",
                root_span_id=_span_hex(1),
            )
        with pytest.raises(ValueError):
            TelemetryParentContext(
                request_id="req-4",
                trace_id=TRACE_HEX,
                trace_mode="local_client",
            )

        att = SshAttemptRecord(attempt_no=1, duration_ns=250_000, outcome="ok")
        assert att.attempt_no == 1
        with pytest.raises(ValueError):
            SshAttemptRecord(attempt_no=0, duration_ns=10, outcome="ok")

        sentinel = ReplaySentinelCredentials()
        assert is_replay_sentinel_credentials(sentinel)
        assert not is_replay_sentinel_credentials({"is_replay_sentinel": True})
        assert "ReplaySentinelCredentials" in repr(sentinel)
        assert "PRIVATE KEY" not in repr(sentinel)
        assert str(sentinel) == repr(sentinel)

        report = TraceLookupReport(
            trace_id=local_tid,
            trace_mode="local_client",
            env="client",
            correlation_status="correlated",
            complete=True,
            incomplete=False,
            request_id="req-2",
            scope_kind="session",
            scope_id="sess-1",
            sqlite_event_ids=("evt-1",),
            json_log_event_ids=("evt-1",),
            gaps=(TraceGap(code="none"),),
        )
        assert report.complete is True


# ===========================================================================
# 2. Safe JSON Log Filter & Pydantic Strictness (01b, 01.5, O-01-T07, O-01-T08)
# ===========================================================================


class _TrapGetMessageLogRecord(logging.LogRecord):
    """Test LogRecord that fails loudly if any filter or formatter invokes getMessage()."""

    def getMessage(self) -> str:
        raise AssertionError("SafeJsonLoggingFilter MUST NEVER call record.getMessage() on raw records!")


def _make_captured_logger(
    name: str,
    *,
    env: str,
    raw_secrets: tuple[str, ...] = (),
) -> tuple[logging.Logger, io.StringIO]:
    buf = io.StringIO()
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.filters.clear()
    logger.setLevel(logging.DEBUG)
    logger.propagate = False

    handler = logging.StreamHandler(buf)
    handler.setLevel(logging.DEBUG)
    handler.addFilter(
        SafeJsonLoggingFilter(
            env=env,  # type: ignore[arg-type]
            raw_secrets=raw_secrets,
            clock_utc=lambda: FIXED_UTC,
        )
    )
    handler.setFormatter(
        SafeJsonPassthroughFormatter(
            env=env,  # type: ignore[arg-type]
            clock_utc=lambda: FIXED_UTC,
        )
    )
    logger.addHandler(handler)
    return logger, buf


class TestSafeLogAndSpanValidation:
    def test_safe_log_record_schema_strictness_and_invariants(self) -> None:
        assert SafeJsonLogEntry is SafeLogRecord
        assert LOG_SCHEMA_VERSION == 1

        local_tid = make_local_trace_id()
        rec = SafeLogRecord(
            observed_at_utc=FIXED_UTC,
            level="INFO",
            env="client",
            logger="stackhand.app.sessions",
            event="session.opened",
            trace_id=local_tid,
            trace_mode="local_client",
            request_id="req-001",
            scope_kind="session",
            scope_id="sess-001",
            seq=1,
            http_method="POST",
            http_route="/sessions/{session_id}/input",
            http_status=200,
        )
        dumped = json.loads(rec.model_dump_json(exclude_none=True))
        assert dumped["log_version"] == 1
        assert dumped["trace_id"] == local_tid
        assert "span_id" not in dumped
        assert "parent_span_id" not in dumped

        # Client mode forbids span_id / parent_span_id / otel_eval
        with pytest.raises(ValidationError):
            SafeLogRecord(
                observed_at_utc=FIXED_UTC,
                level="INFO",
                env="client",
                logger="stackhand.app",
                event="model.started",
                trace_id=local_tid,
                trace_mode="local_client",
                span_id=_span_hex(1),
            )
        with pytest.raises(ValidationError):
            SafeLogRecord(
                observed_at_utc=FIXED_UTC,
                level="INFO",
                env="client",
                logger="stackhand.app",
                event="model.started",
                trace_id=TRACE_HEX,
                trace_mode="otel_eval",
            )

        # Fallback record MUST NOT carry seq
        with pytest.raises(ValidationError):
            SafeLogRecord(
                observed_at_utc=FIXED_UTC,
                level="ERROR",
                env="client",
                logger="stackhand.app.fallback",
                event="system.error.fallback",
                fallback=True,
                seq=5,
            )
        ok_fb = SafeLogRecord(
            observed_at_utc=FIXED_UTC,
            level="ERROR",
            env="client",
            logger="stackhand.app.fallback",
            event="system.error.fallback",
            fallback=True,
            step="journal_append",
            reason_code="sqlite_unavailable",
        )
        assert ok_fb.seq is None

        # Extra fields, strict types (bool-as-int / str-as-int), query strings, and IPs rejected
        with pytest.raises(ValidationError):
            SafeLogRecord.model_validate(
                {
                    "observed_at_utc": FIXED_UTC,
                    "level": "INFO",
                    "env": "eval",
                    "logger": "stackhand.app",
                    "event": "session.opened",
                    "extra_forbidden": "oops",
                }
            )
        with pytest.raises(ValidationError):
            SafeLogRecord.model_validate(
                {
                    "observed_at_utc": FIXED_UTC,
                    "level": "INFO",
                    "env": "eval",
                    "logger": "stackhand.app",
                    "event": "session.opened",
                    "seq": True,
                }
            )
        with pytest.raises(ValidationError):
            SafeLogRecord(
                observed_at_utc=FIXED_UTC,
                level="INFO",
                env="eval",
                logger="stackhand.app",
                event="http.access",
                http_route="/sessions/sess-1?token=secret",
            )
        with pytest.raises(ValidationError):
            SafeLogRecord(
                observed_at_utc=FIXED_UTC,
                level="INFO",
                env="eval",
                logger="stackhand.app",
                event="http.access",
                scope_id="10.0.1.11",
            )

    def test_filter_valid_untrusted_malformed_secret_and_uvicorn_records(self) -> None:
        canary_key = "CANARY-SSH-KEY-9876543210-SECRET"
        canary_pem = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary_key}\n-----END OPENSSH PRIVATE KEY-----"
        canary_ip = "198.51.100.42"
        canary_fixture = "fixture://CANARY_FIXTURE_REF_SECRET"
        canary_err = "CANARY_ERROR_DETAIL_SECRET"
        canary_query = "CANARY_QUERY_TOKEN_SECRET"

        logger, buf = _make_captured_logger(
            "stackhand.test.safe_filter",
            env="client",
            raw_secrets=(canary_key,),
        )

        # (a) Valid structured SafeLogRecord
        local_tid = make_local_trace_id()
        emit_safe_log(
            logger,
            logging.INFO,
            SafeLogRecord(
                observed_at_utc=FIXED_UTC,
                level="INFO",
                env="client",
                logger="stackhand.test.safe_filter",
                event="request.accepted",
                trace_id=local_tid,
                trace_mode="local_client",
                request_id="req-ok-1",
                scope_kind="session",
                scope_id="sess-ok-1",
                seq=1,
            ),
        )

        # (b) Untrusted logger.info with secret args, exc_info=True, and dangerous extra keys
        try:
            raise RuntimeError(f"boom {canary_key} on {canary_ip}")
        except RuntimeError:
            logger.exception(
                "SSH key %s host %s",
                canary_key,
                canary_ip,
                extra={"fixture_ref": canary_fixture, "error_detail": canary_err},
            )

        # (c) Malformed structured payload with extra forbidden field
        logger.info(
            "safe_log",
            extra={
                SAFE_LOG_EXTRA_ATTR: {
                    "event": "model.started",
                    "prompt": f"user asked about {canary_ip}",
                }
            },
        )

        # (d) Secret / PEM injected into an allowed field
        logger.info(
            "safe_log",
            extra={
                SAFE_LOG_EXTRA_ATTR: {
                    "event": "request.accepted",
                    "request_id": canary_pem,
                }
            },
        )
        # Also raw_secret substring inside a syntactically valid ID
        logger.info(
            "safe_log",
            extra={
                SAFE_LOG_EXTRA_ATTR: {
                    "event": "request.accepted",
                    "request_id": canary_key,
                }
            },
        )

        lines = [line for line in buf.getvalue().splitlines() if line.strip()]
        assert len(lines) == 5
        full_output = buf.getvalue()
        for canary in (canary_key, canary_pem, canary_ip, canary_fixture, canary_err, "RuntimeError"):
            assert canary not in full_output

        parsed = [json.loads(line) for line in lines]
        assert parsed[0]["event"] == "request.accepted"
        assert parsed[0]["trace_id"] == local_tid
        assert parsed[0]["seq"] == 1
        for rejected in parsed[1:]:
            assert rejected["event"] == "log.rejected"
            assert rejected["reason_code"] == "log_projection_failed"
            assert rejected["unbound"] is True
            assert "seq" not in rejected

        # (e) Uvicorn access & error logs: drop client IP, query string, and raw args
        uv_access, uv_buf = _make_captured_logger("uvicorn.access", env="client")
        uv_access.info(
            '%s - "%s %s HTTP/%s" %d',
            (canary_ip, 54321),
            "POST",
            f"/sessions/sess-abc/input?token={canary_query}",
            "1.1",
            200,
        )
        uv_access.info(
            '%s - "%s %s HTTP/%s" %d',
            (canary_ip, 54321),
            "GET",
            f"/unknown/{canary_query}",
            "1.1",
            404,
        )
        uv_err, uv_err_buf = _make_captured_logger("uvicorn.error", env="client")
        uv_err.info("Started server process [%d]", 4242)
        uv_err.error("Unexpected host %s secret %s", canary_ip, canary_key)

        uv_raw = uv_buf.getvalue() + uv_err_buf.getvalue()
        assert canary_ip not in uv_raw
        assert canary_query not in uv_raw
        assert canary_key not in uv_raw

        uv_lines = [json.loads(line) for line in uv_buf.getvalue().splitlines() if line.strip()]
        assert uv_lines[0]["event"] == "http.access"
        assert uv_lines[0]["http_method"] == "POST"
        assert uv_lines[0]["http_route"] == "/sessions/{session_id}/input"
        assert uv_lines[0]["http_status"] == 200
        assert uv_lines[1]["event"] == "http.access"
        assert "http_route" not in uv_lines[1]
        assert uv_lines[1]["reason_code"] == "route_omitted"

        uv_err_lines = [json.loads(line) for line in uv_err_buf.getvalue().splitlines() if line.strip()]
        assert uv_err_lines[0]["event"] == "uvicorn.server_started"
        assert uv_err_lines[1]["event"] == "uvicorn.lifecycle"
        assert uv_err_lines[1]["reason_code"] == "uvicorn_message_omitted"

    def test_filter_never_calls_get_message_and_formatter_blocks_unfiltered(self) -> None:
        log_filter = SafeJsonLoggingFilter(env="eval", clock_utc=lambda: FIXED_UTC)
        trap_rec = _TrapGetMessageLogRecord(
            name="untrusted.library",
            level=logging.ERROR,
            pathname="/app/secret.py",
            lineno=99,
            msg="Secret %s",
            args=("CANARY_NEVER_FORMAT_ME",),
            exc_info=None,
        )
        projected = log_filter.filter(trap_rec)
        assert projected is not trap_rec
        assert projected.args == ()
        assert projected.exc_info is None
        parsed = json.loads(projected.msg)
        assert parsed["event"] == "log.rejected"
        assert parsed["reason_code"] == "log_projection_failed"
        assert "CANARY_NEVER_FORMAT_ME" not in projected.msg

        # Defense-in-depth: formatter alone rejects unfiltered raw records too
        formatter = SafeJsonPassthroughFormatter(env="client", clock_utc=lambda: FIXED_UTC)
        out = formatter.format(trap_rec)
        assert "CANARY_NEVER_FORMAT_ME" not in out
        assert json.loads(out)["reason_code"] == "unfiltered_log_rejected"

    def test_span_name_attributes_and_event_validation(self) -> None:
        assert validate_span_name("stackhand.request.work_prompt") == "stackhand.request.work_prompt"
        assert validate_span_name("stackhand.tool.host.volumes_usage") == "stackhand.tool.host.volumes_usage"
        for bad_name in ("has space", "UpperCase", "span_10.0.1.11", "-----BEGIN PRIVATE KEY-----", "a"):
            with pytest.raises(ValueError):
                validate_span_name(bad_name)

        attrs = SafeSpanAttributes.model_validate(
            {
                "openinference.span.kind": "LLM",
                "session.id": "sess-1",
                "stackhand.env": "eval",
                "stackhand.role": "local",
                "stackhand.attempt_no": 1,
                "llm.model_name": "stackhand-qwen38-27b:q8",
                "llm.token_count.prompt": 0,
                "llm.token_count.completion": 7,
                "llm.token_count.total": 7,
                "exception.type": "TimeoutError",
            }
        )
        otel = attrs.to_otel_dict()
        assert otel["openinference.span.kind"] == "LLM"
        assert otel["llm.token_count.prompt"] == 0
        assert otel["exception.type"] == "TimeoutError"

        for forbidden_attr in (
            {"exception.message": "raw error text"},
            {"error_detail": "some detail"},
            {"comment": "user comment"},
            {"fixture_ref": "fixture://secret"},
            {"ssh_key": "abc"},
            {"conn_ip": "10.0.1.11"},
            {"stackhand.request_id": "10.0.1.11"},
        ):
            with pytest.raises(ValidationError):
                SafeSpanAttributes.model_validate(forbidden_attr)

        ev_attrs = validate_span_event_attributes(
            "ssh.connect.attempt",
            {
                "attempt_no": 1,
                "duration_ns": 120_000,
                "outcome": "auth_rejected",
                "terminates_retry": False,
                "error_code": "auth_rejected",
            },
        )
        assert ev_attrs["attempt_no"] == 1
        assert ev_attrs["terminates_retry"] is False

        for bad_ev in (
            {"exception.message": "raw exc"},
            {"error_detail": "raw detail"},
            {"comment": "text"},
            {"fixture_ref": "f://1"},
            {"outcome": "free text with spaces"},
            {"attempt_no": -1},
            {"outcome": {"nested": "dict"}},
        ):
            with pytest.raises(ValueError):
                validate_span_event_attributes("ssh.connect.attempt", bad_ev)

        assert "fixture_ref" in FORBIDDEN_EXPORT_KEYS
        assert contains_secret_or_forbidden_material(SecretStr("topsecret"))
        assert contains_secret_or_forbidden_material("Bearer eyJhbGciOiJIUzI1NiJ9.payload")
        assert contains_secret_or_forbidden_material({"nested": {"conn-ssh-key": "x"}})
        assert not contains_secret_or_forbidden_material({"input_tokens": 120, "prompt_hash": "abc123"})

        rej = build_rejected_log_record(env="eval", logger_name="bad logger name!", reason_code="BAD CODE!")
        assert rej.logger == "stackhand.logging"
        assert rej.reason_code == "log_projection_failed"

    @pytest.mark.parametrize(
        "prose",
        [
            "Let me start with the basic checks that can be done in parallel.",
            "basic metrics",
            "basic info",
            "basic authentication",
            "basic system",
            "basic inspection",
            "basic Healthcheck",
            "bearer token",
            "bearer scheme",
            "bearer Token",
            "First I will gather the basic metrics.",
            "Let me run basic inspection.",
            "Verify basic authentication.",
            "Never print a bearer token.",
            "Using the bearer scheme.",
        ],
    )
    def test_has_auth_scheme_secret_allows_natural_language_prose(self, prose: str) -> None:
        assert has_auth_scheme_secret(prose) is False
        assert contains_secret_or_forbidden_material(prose) is False

    @pytest.mark.parametrize(
        "secret_text",
        [
            "Bearer SECRET_CANARY_123",
            "Bearer eyJhbGciOiJIUzI1NiJ9.abc",
            "Bearer sk-abc123",
            "Bearer abcdef123",
            "Bearer my_token",
            "Bearer aBcDeFg",
            "Bearer ALLCAPS",
            "Basic dXNlcjpwYXNz",
            "Basic YWRtaW46cGFzcw==",
            "Basic SECRET_CANARY",
            "Authorization: Basic secret123",
            "Authorization: Bearer lowercaseword",
            "Authorization: Bearer abcdef",
            "authorization=Bearer someword",
            "Let me run basic checks then leak Bearer SECRET_CANARY_123",
            "basic inspection before Basic dXNlcjpwYXNz",
            "bearer bearer SECRET_CANARY_123",
        ],
    )
    def test_has_auth_scheme_secret_rejects_real_http_credentials(self, secret_text: str) -> None:
        assert has_auth_scheme_secret(secret_text) is True
        assert contains_secret_or_forbidden_material(secret_text) is True


# ===========================================================================
# 3. OpenInference Eval-Only Adapter (02b, 03a, O-02-T08, O-03-T12)
# ===========================================================================


class TestOpenInferenceAdapter:
    def test_token_count_attributes_null_and_zero_semantics(self) -> None:
        assert build_token_count_attributes(0, 7, env="eval") == {
            "llm.token_count.prompt": 0,
            "llm.token_count.completion": 7,
            "llm.token_count.total": 7,
        }
        assert build_token_count_attributes(12, None, env="eval") == {
            "llm.token_count.prompt": 12,
        }
        assert build_token_count_attributes(None, 5, env="eval") == {
            "llm.token_count.completion": 5,
        }
        assert build_token_count_attributes(None, None, env="eval") == {}

        with pytest.raises(TypeError):
            build_token_count_attributes(True, 1, env="eval")
        with pytest.raises(TypeError):
            build_token_count_attributes(1, False, env="eval")
        with pytest.raises(ValueError):
            build_token_count_attributes(-1, 5, env="eval")
        with pytest.raises(ValueError):
            build_token_count_attributes(5, -2, env="eval")

    def test_llm_tool_chain_agent_attributes_and_forbidden_rejection(self) -> None:
        llm_attrs = build_llm_span_attributes(
            env="eval",
            model_name="stackhand-qwen38-27b:q8",
            provider="ollama",
            system="ollama",
            prompt_eval_count=100,
            eval_count=25,
            safe_input={"role": "local", "input_tokens": 100, "tools_count": 14},
            safe_output={"status": "ok", "tool_calls_count": 1, "format_valid": True},
            session_id="sess-42",
            metadata={"attempt_no": 1, "is_fixture": False},
        )
        assert llm_attrs["openinference.span.kind"] == "LLM"
        assert llm_attrs["llm.model_name"] == "stackhand-qwen38-27b:q8"
        assert llm_attrs["llm.provider"] == "ollama"
        assert llm_attrs["llm.system"] == "ollama"
        assert llm_attrs["llm.token_count.prompt"] == 100
        assert llm_attrs["llm.token_count.completion"] == 25
        assert llm_attrs["llm.token_count.total"] == 125
        assert llm_attrs["input.mime_type"] == "application/json"
        assert llm_attrs["output.mime_type"] == "application/json"
        assert json.loads(llm_attrs["input.value"])["input_tokens"] == 100
        assert json.loads(llm_attrs["output.value"])["format_valid"] is True
        assert llm_attrs["session.id"] == "sess-42"
        assert json.loads(llm_attrs["metadata"])["attempt_no"] == 1

        tool_attrs = build_tool_span_attributes(
            env="eval",
            tool_name="host.volumes_usage",
            safe_input={"window_duration_s": 3600, "has_window": True},
            safe_output={"outcome": "ok", "rows_count": 2, "truncated": False},
            session_id="sess-42",
        )
        assert tool_attrs["openinference.span.kind"] == "TOOL"
        assert tool_attrs["tool.name"] == "host.volumes_usage"
        assert json.loads(tool_attrs["tool.parameters"])["window_duration_s"] == 3600
        assert tool_attrs["input.mime_type"] == "application/json"
        assert tool_attrs["output.mime_type"] == "application/json"
        assert tool_attrs["session.id"] == "sess-42"

        # safe_input=None still passes required parameters={} to get_tool_attributes
        tool_minimal = build_tool_span_attributes(env="eval", tool_name="host.now_resources")
        assert tool_minimal["tool.name"] == "host.now_resources"
        assert tool_minimal["tool.parameters"] == "{}"

        chain_attrs = build_chain_or_agent_span_attributes(
            env="eval",
            span_kind="CHAIN",
            session_id="sess-42",
            safe_input={"request_kind": "work_prompt"},
            safe_output={"close_reason": "answered"},
        )
        assert chain_attrs["openinference.span.kind"] == "CHAIN"
        agent_attrs = build_chain_or_agent_span_attributes(
            env="eval",
            span_kind="AGENT",
            session_id="sess-42",
        )
        assert agent_attrs["openinference.span.kind"] == "AGENT"

        # Every forbidden key and secret marker MUST be rejected before serialization
        for bad_dict in (
            {"fixture_ref": "fixture://handle"},
            {"wire_str": '{"data": []}'},
            {"ssh_key": "raw-key"},
            {"thinking": "chain of thought"},
            {"error_detail": "raw stacktrace"},
            {"comment": "free-text comment"},
            {"nested": {"raw_ollama_tool_calls_json": "[]"}},
            {"safe_key": "-----BEGIN PRIVATE KEY-----\nABC\n-----END PRIVATE KEY-----"},
            {"safe_key": "10.0.1.11"},
            {"safe_key": SecretStr("topsecret")},
        ):
            with pytest.raises(ValueError):
                build_safe_io_attributes(env="eval", safe_input=bad_dict)
            with pytest.raises(ValueError):
                build_safe_io_attributes(env="eval", safe_output=bad_dict)
            with pytest.raises(ValueError):
                build_tool_span_attributes(env="eval", tool_name="host.volumes_usage", metadata=bad_dict)


# ===========================================================================
# 4. RFC 6901 JSON Pointer Evidence Resolver (03d, O-03-T12)
# ===========================================================================


class TestJsonPointerResolver:
    def test_volumes_usage_two_windows_and_handle_error(self) -> None:
        win1_payload = {
            "name": "host.volumes_usage",
            "outcome": "ok",
            "result": {
                "data": [{"mount": "/", "used_pct": 45, "nullable_note": None}],
                "period": {"start": "2026-10-27T08:00:00Z", "end": "2026-10-27T09:00:00Z"},
                "warnings": [],
                "truncated": False,
            },
        }
        win2_payload = {
            "name": "host.volumes_usage",
            "outcome": "ok",
            "result": {
                "data": [{"mount": "/", "used_pct": 81}],
                "period": {"start": "2026-10-27T09:00:00Z", "end": "2026-10-27T10:00:00Z"},
                "warnings": [],
                "truncated": False,
            },
        }
        ptr = build_json_pointer(["result", "data", 0, "used_pct"])
        assert ptr == "/result/data/0/used_pct"

        r1 = resolve_evidence_pointer(win1_payload, ptr)
        assert r1.found is True and r1.value == 45 and r1.reason == "ok"
        r2 = resolve_evidence_pointer(win2_payload, ptr)
        assert r2.found is True and r2.value == 81 and r2.reason == "ok"

        v_ok = verify_evidence_value(win2_payload, ptr, 81)
        assert v_ok.matched is True and v_ok.reason == "ok"

        v_val_mismatch = verify_evidence_value(win1_payload, ptr, 81)
        assert v_val_mismatch.matched is False and v_val_mismatch.found is True
        assert v_val_mismatch.reason == "value_mismatch"
        assert v_val_mismatch.actual == 45

        # HandleError path
        err_payload = {
            "name": "host.volumes_usage",
            "outcome": "error",
            "error": {"code": "infra", "subcode": "timeout", "comment": "x", "example": "y"},
        }
        v_err = verify_evidence_value(err_payload, "/error/code", "infra")
        assert v_err.matched is True and v_err.actual == "infra"

    def test_null_vs_missing_end_of_list_escaping_and_strict_types(self) -> None:
        doc = {
            "a~b": {"c/d": [None, 81, 1]},
            "result": {"data": [{"used_pct": 81}]},
        }
        # Escaping ~ and /
        escaped = build_json_pointer(["a~b", "c/d", 0])
        assert escaped == "/a~0b/c~1d/0"

        # JSON null vs missing key
        res_null = resolve_evidence_pointer(doc, escaped)
        assert res_null.found is True and res_null.value is None and res_null.reason == "ok"

        res_missing = resolve_evidence_pointer(doc, "/result/data/1/used_pct")
        assert res_missing.found is False and res_missing.value is MISSING and res_missing.reason == "missing"

        # Reject RFC 6901 '-' (EndOfList) at leaf AND mid-path
        res_eol_leaf = resolve_evidence_pointer(doc, "/result/data/-")
        assert res_eol_leaf.found is False and res_eol_leaf.reason == "end_of_list_rejected"
        res_eol_mid = resolve_evidence_pointer(doc, "/result/data/-/used_pct")
        assert res_eol_mid.found is False and res_eol_mid.reason == "end_of_list_rejected"

        # Malformed pointers
        for bad_ptr in ("result/data", "/a~2b", "/a~"):
            r = resolve_evidence_pointer(doc, bad_ptr)
            assert r.found is False and r.reason == "invalid_pointer"

        # Strict type mismatches: str vs int, bool vs int, float vs int
        assert not strict_json_equal("81", 81)
        assert not strict_json_equal(True, 1)
        assert not strict_json_equal(81.0, 81)
        assert strict_json_equal({"a": [1, True, None]}, {"a": [1, True, None]})

        v_str = verify_evidence_value(doc, "/result/data/0/used_pct", "81")
        assert v_str.matched is False and v_str.found is True and v_str.reason == "type_mismatch"
        v_bool = verify_evidence_value(doc, "/a~0b/c~1d/2", True)
        assert v_bool.matched is False and v_bool.found is True and v_bool.reason == "type_mismatch"


# ===========================================================================
# 5. Phoenix Span Tree Verifier & 01c Prototype (O-01-T04, O-01-T08, 05.7)
# ===========================================================================


def _build_chain_tree(trace_id: str, count: int) -> list[SpanTriple]:
    spans: list[SpanTriple] = []
    for i in range(1, count + 1):
        parent = None if i == 1 else _span_hex(i - 1)
        spans.append(SpanTriple(trace_id=trace_id, span_id=_span_hex(i), parent_span_id=parent))
    return spans


def _to_rest_span(triple: SpanTriple) -> dict[str, Any]:
    item: dict[str, Any] = {
        "name": f"span-{triple.span_id}",
        "context": {"trace_id": triple.trace_id, "span_id": triple.span_id},
        "span_kind": "CHAIN",
        "start_time": "2026-12-18T17:00:00Z",
        "end_time": "2026-12-18T17:00:01Z",
        "status_code": "OK",
    }
    if triple.parent_span_id is not None:
        item["parent_id"] = triple.parent_span_id
    return item


def _to_otlp_span(triple: SpanTriple, *, use_base64: bool = True) -> dict[str, Any]:
    def _enc(hex_str: str) -> str:
        if use_base64:
            return base64.b64encode(bytes.fromhex(hex_str)).decode("ascii")
        return hex_str

    item: dict[str, Any] = {
        "traceId": _enc(triple.trace_id),
        "spanId": _enc(triple.span_id),
        "name": f"span-{triple.span_id}",
    }
    if triple.parent_span_id is not None:
        item["parentSpanId"] = _enc(triple.parent_span_id)
    return item


def _make_mock_phoenix_transport(
    all_spans: list[SpanTriple],
    *,
    phoenix_version: str = "20.16.0",
    page_size: int = 100,
    redirect_status: int | None = None,
    captured_requests: list[httpx.Request] | None = None,
) -> httpx.MockTransport:
    def _handler(request: httpx.Request) -> httpx.Response:
        if captured_requests is not None:
            captured_requests.append(request)
        if redirect_status is not None:
            return httpx.Response(redirect_status, headers={"Location": "http://127.0.0.1:9999/evil"})

        path = request.url.path
        if path.endswith("/arize_phoenix_version"):
            if phoenix_version == "404":
                return httpx.Response(404, text="not found")
            return httpx.Response(200, text=phoenix_version)

        params = parse_qs(request.url.query.decode("utf-8"))
        requested_tids = set(params.get("trace_id", []))
        req_limit = int(params.get("limit", [str(page_size)])[0])
        cursor_str = params.get("cursor", ["0"])[0]
        offset = int(cursor_str)

        filtered = [sp for sp in all_spans if not requested_tids or sp.trace_id in requested_tids]
        effective_page = min(page_size, req_limit)
        chunk = filtered[offset : offset + effective_page]
        next_offset = offset + len(chunk)
        next_cursor = str(next_offset) if next_offset < len(filtered) else None

        if path.endswith("/spans/otlpv1"):
            return httpx.Response(
                200,
                json={
                    "resourceSpans": [
                        {
                            "scopeSpans": [
                                {
                                    "spans": [
                                        _to_otlp_span(sp, use_base64=(i % 2 == 0))
                                        for i, sp in enumerate(chunk)
                                    ]
                                }
                            ]
                        }
                    ],
                    "next_cursor": next_cursor,
                },
            )

        if path.endswith("/spans"):
            return httpx.Response(
                200,
                json={
                    "data": [_to_rest_span(sp) for sp in chunk],
                    "next_cursor": next_cursor,
                },
            )

        return httpx.Response(404, text="unknown path")

    return httpx.MockTransport(_handler)


class TestPhoenixSpanTreeVerifier:
    def test_101_spans_multi_page_parity_across_all_three_modes(self) -> None:
        """101 spans (100 on page 1, 1 on page 2) + foreign noise normalize identically across 3 modes."""
        expected = _build_chain_tree(TRACE_HEX, 101)
        foreign = _build_chain_tree(FOREIGN_TRACE_HEX, 5)
        transport = _make_mock_phoenix_transport(expected + foreign)

        res_client = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006/v1/traces",
            trace_id=TRACE_HEX,
            limit=102,
            mode="phoenix_client",
            transport=transport,
        )
        res_httpx = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=102,
            mode="httpx",
            transport=transport,
        )
        res_otlp = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=102,
            mode="httpx_otlpv1",
            transport=transport,
        )

        assert res_client.ok and res_client.mode == "phoenix_client" and res_client.pages_fetched == 2
        assert res_httpx.ok and res_httpx.mode == "httpx_spans" and res_httpx.pages_fetched == 2
        assert res_otlp.ok and res_otlp.mode == "httpx_otlpv1" and res_otlp.pages_fetched == 2

        # All 3 representations normalize parent_id / parent_span_id / parentSpanId identically!
        assert res_client.spans == tuple(expected)
        assert res_httpx.spans == res_client.spans
        assert res_otlp.spans == res_client.spans
        assert not res_client.truncated_at_limit
        assert not res_httpx.truncated_at_limit

        ver = verify_span_tree(
            expected,
            res_client.spans,
            trace_id=TRACE_HEX,
            fetch_ok=res_client.ok,
            truncated_fetch=res_client.truncated_at_limit,
            fetch_mode=res_client.mode,
        )
        assert ver.ok is True
        assert ver.complete is True
        assert ver.expected_count == 101
        assert ver.observed_count == 101
        assert ver.root_span_ids == (_span_hex(1),)
        assert ver.missing_span_ids == ()
        assert ver.extra_span_ids == ()
        assert ver.parent_mismatches == ()

        # Also test O-05.7 span existence check on page 2 span #101 and unknown span
        assert verify_phoenix_span_exists(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            span_id=_span_hex(101),
            mode="phoenix_client",
            transport=transport,
        ) == (True, None)
        assert verify_phoenix_span_exists(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            span_id=_span_hex(101),
            mode="httpx",
            transport=transport,
        ) == (True, None)
        assert verify_phoenix_span_exists(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            span_id=_span_hex(999),
            mode="phoenix_client",
            transport=transport,
        ) == (False, "span_not_found")

    def test_tampered_parent_on_page_2_and_extra_spans_detected(self) -> None:
        expected = _build_chain_tree(TRACE_HEX, 101)
        # Tamper parent of span #101 (on page 2)
        tampered = list(expected)
        tampered[-1] = SpanTriple(trace_id=TRACE_HEX, span_id=_span_hex(101), parent_span_id=_span_hex(1))
        transport_tampered = _make_mock_phoenix_transport(tampered)

        for mode in ("phoenix_client", "httpx"):
            fetched = fetch_phoenix_trace_spans(
                "http://127.0.0.1:6006",
                trace_id=TRACE_HEX,
                limit=102,
                mode=mode,  # type: ignore[arg-type]
                transport=transport_tampered,
            )
            ver = verify_span_tree(expected, fetched.spans, trace_id=TRACE_HEX, fetch_mode=fetched.mode)
            assert ver.ok is False
            assert ver.parent_mismatches == ((_span_hex(101), _span_hex(100), _span_hex(1)),)

        # Add 3 extra spans: limit=N+1 detects excess & truncation; limit=None drains ALL 3 extras!
        with_extras = expected + [
            SpanTriple(trace_id=TRACE_HEX, span_id=_span_hex(201), parent_span_id=_span_hex(1)),
            SpanTriple(trace_id=TRACE_HEX, span_id=_span_hex(202), parent_span_id=_span_hex(1)),
            SpanTriple(trace_id=TRACE_HEX, span_id=_span_hex(203), parent_span_id=_span_hex(1)),
        ]
        transport_extras = _make_mock_phoenix_transport(with_extras)

        # N+1 = 102 catches excess immediately
        res_n1 = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=102,
            mode="phoenix_client",
            transport=transport_extras,
        )
        assert res_n1.ok is True
        assert res_n1.truncated_at_limit is True
        ver_n1 = verify_span_tree(
            expected,
            res_n1.spans,
            trace_id=TRACE_HEX,
            truncated_fetch=res_n1.truncated_at_limit,
        )
        assert ver_n1.ok is False
        assert ver_n1.complete is False
        assert ver_n1.incomplete_reason == "truncated_fetch"
        assert _span_hex(201) in ver_n1.extra_span_ids

        # limit=None drains to end of cursor and lists ALL 3 excess spans
        res_all = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=None,
            mode="phoenix_client",
            transport=transport_extras,
        )
        assert res_all.ok is True
        assert res_all.mode == "httpx_spans"
        assert res_all.truncated_at_limit is False
        ver_all = verify_span_tree(expected, res_all.spans, trace_id=TRACE_HEX)
        assert ver_all.ok is False
        assert ver_all.extra_span_ids == (_span_hex(201), _span_hex(202), _span_hex(203))

    def test_auto_mode_falls_back_on_old_phoenix_version_and_handles_anomalies(self) -> None:
        expected = _build_chain_tree(TRACE_HEX, 3)
        old_transport = _make_mock_phoenix_transport(expected, phoenix_version="12.0.0")
        res = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=4,
            mode="auto",
            transport=old_transport,
        )
        assert res.ok is True
        assert res.mode == "httpx_spans"
        assert res.spans == tuple(expected)

        # Graph anomaly checks in verify_span_tree
        # 1) Cycle
        cycled = [
            SpanTriple(TRACE_HEX, _span_hex(1), None),
            SpanTriple(TRACE_HEX, _span_hex(2), _span_hex(3)),
            SpanTriple(TRACE_HEX, _span_hex(3), _span_hex(2)),
        ]
        ver_cycle = verify_span_tree(expected, cycled, trace_id=TRACE_HEX)
        assert ver_cycle.ok is False
        assert set(ver_cycle.cycle_span_ids) == {_span_hex(2), _span_hex(3)}
        assert set(ver_cycle.unreachable_span_ids) == {_span_hex(2), _span_hex(3)}

        # 2) Orphan / unreachable span
        orphaned = [
            SpanTriple(TRACE_HEX, _span_hex(1), None),
            SpanTriple(TRACE_HEX, _span_hex(2), _span_hex(1)),
            SpanTriple(TRACE_HEX, _span_hex(3), _span_hex(999)),
        ]
        ver_orphan = verify_span_tree(expected, orphaned, trace_id=TRACE_HEX)
        assert ver_orphan.ok is False
        assert ver_orphan.unreachable_span_ids == (_span_hex(3),)

        # 3) Multiple roots
        multi_root = [
            SpanTriple(TRACE_HEX, _span_hex(1), None),
            SpanTriple(TRACE_HEX, _span_hex(2), None),
            SpanTriple(TRACE_HEX, _span_hex(3), _span_hex(2)),
        ]
        ver_roots = verify_span_tree(expected, multi_root, trace_id=TRACE_HEX)
        assert ver_roots.ok is False
        assert ver_roots.root_span_ids == (_span_hex(1), _span_hex(2))

        # 4) Missing & duplicate span_ids
        dup_and_missing = [
            SpanTriple(TRACE_HEX, _span_hex(1), None),
            SpanTriple(TRACE_HEX, _span_hex(2), _span_hex(1)),
            SpanTriple(TRACE_HEX, _span_hex(2), _span_hex(1)),
        ]
        ver_dup = verify_span_tree(expected, dup_and_missing, trace_id=TRACE_HEX)
        assert ver_dup.ok is False
        assert ver_dup.missing_span_ids == (_span_hex(3),)
        assert ver_dup.duplicate_span_ids == (_span_hex(2),)

        # 5) Unreachable Phoenix
        def _fail_transport(_req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused")

        res_down = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=4,
            mode="httpx",
            transport=httpx.MockTransport(_fail_transport),
        )
        assert res_down.ok is False
        assert res_down.error_reason == "phoenix_unreachable"
        ver_down = verify_span_tree(
            expected,
            res_down.spans,
            trace_id=TRACE_HEX,
            fetch_ok=res_down.ok,
            fetch_error_reason=res_down.error_reason,
        )
        assert ver_down.ok is False
        assert ver_down.complete is False
        assert ver_down.incomplete_reason == "phoenix_unreachable"

        # 6) normalize_phoenix_span handles flat OTLP + REST shapes
        assert normalize_phoenix_span(
            {"trace_id": TRACE_HEX, "span_id": _span_hex(1), "parent_span_id": ""}
        ) == SpanTriple(TRACE_HEX, _span_hex(1), None)

    def test_proxy_env_headers_and_redirects_blocked_for_both_modes(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """O-01-T04 / 01c: ZERO proxy hits, ZERO ambient env headers, and HTTP 302 blocked."""
        expected = _build_chain_tree(TRACE_HEX, 3)

        # 1) Start a real loopback TCP proxy trap that records any connection attempt
        proxy_hits: list[int] = []
        proxy_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        proxy_sock.bind(("127.0.0.1", 0))
        proxy_sock.listen(5)
        proxy_sock.settimeout(0.2)
        proxy_port = proxy_sock.getsockname()[1]
        stop_event = threading.Event()

        def _proxy_trap() -> None:
            while not stop_event.is_set():
                try:
                    conn, _ = proxy_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                proxy_hits.append(1)
                conn.close()

        proxy_thread = threading.Thread(target=_proxy_trap, daemon=True)
        proxy_thread.start()

        # 2) Start a real loopback mock Phoenix server capturing all raw headers
        seen_headers: list[dict[str, str]] = []

        class _PhoenixHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return None

            def do_GET(self) -> None:
                seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                parsed = urlsplit(self.path)
                if parsed.path == "/arize_phoenix_version":
                    body = b"20.16.0"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if parsed.path == "/v1/projects/default/spans":
                    body = json.dumps(
                        {"data": [_to_rest_span(sp) for sp in expected], "next_cursor": None}
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        phoenix_srv = HTTPServer(("127.0.0.1", 0), _PhoenixHandler)
        phoenix_port = phoenix_srv.server_address[1]
        phoenix_thread = threading.Thread(target=phoenix_srv.serve_forever, daemon=True)
        phoenix_thread.start()

        env_canary = "CANARY_ENV_HEADER_MUST_NOT_LEAK"
        monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.setenv("PHOENIX_CLIENT_HEADERS", f"x-env-leak={env_canary}")
        monkeypatch.setenv("PHOENIX_API_KEY", env_canary)
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", f"authorization=Bearer {env_canary}")

        try:
            for mode in ("phoenix_client", "httpx"):
                res = fetch_phoenix_trace_spans(
                    f"http://127.0.0.1:{phoenix_port}",
                    trace_id=TRACE_HEX,
                    limit=4,
                    headers={"Authorization": "Bearer explicit-ok", "X-Disallowed": "drop-me"},
                    mode=mode,  # type: ignore[arg-type]
                )
                assert res.ok is True
                assert res.spans == tuple(expected)
        finally:
            stop_event.set()
            proxy_sock.close()
            proxy_thread.join(timeout=2.0)
            phoenix_srv.shutdown()
            phoenix_srv.server_close()
            phoenix_thread.join(timeout=2.0)

        assert proxy_hits == []
        assert len(seen_headers) >= 3  # version + spans for phoenix_client + spans for httpx
        for hdrs in seen_headers:
            serialized = json.dumps(hdrs)
            assert env_canary not in serialized
            assert "x-env-leak" not in hdrs
            assert "x-disallowed" not in hdrs
            assert hdrs.get("authorization") == "Bearer explicit-ok"

        # 3) HTTP 302 redirect is blocked deterministically in BOTH modes
        redirect_transport = _make_mock_phoenix_transport(expected, redirect_status=302)
        for mode in ("phoenix_client", "httpx"):
            res_redir = fetch_phoenix_trace_spans(
                "http://127.0.0.1:6006",
                trace_id=TRACE_HEX,
                limit=4,
                mode=mode,  # type: ignore[arg-type]
                transport=redirect_transport,
            )
            assert res_redir.ok is False
            assert res_redir.error_reason == "phoenix_redirect_blocked"

    def test_span_node_ids_extraction_httpx_phoenix_client_and_backward_compat(self) -> None:
        """O-Hotfix-3: span_node_ids maps lowercase 16-hex span_id -> Relay Global ID in both REST & client modes."""
        # Backward-compatible positional construction (6-arg & 7-arg) defaults span_node_ids to {}
        pos6 = PhoenixFetchResult(TRACE_HEX, "httpx_spans", (), 0, False, True)
        pos7 = PhoenixFetchResult(TRACE_HEX, "httpx_spans", (), 0, False, False, "phoenix_unreachable")
        assert pos6.error_reason is None
        assert pos6.span_node_ids == {}
        assert pos7.error_reason == "phoenix_unreachable"
        assert pos7.span_node_ids == {}

        span_a_upper = "F633543D0C79E6D4"
        span_a_lower = span_a_upper.lower()
        span_b = "0011223344556677"
        span_c_no_id = "8899aabbccddeeff"
        span_d_blank_id = "1122334455667788"
        foreign_span = "deadbeefcafebabe"

        rest_rows = [
            {
                "id": "U3BhbjoxMjg5MA==",
                "name": "root",
                "context": {"trace_id": TRACE_HEX.upper(), "span_id": span_a_upper},
                "span_kind": "CHAIN",
                "start_time": "2026-12-18T17:00:00Z",
                "end_time": "2026-12-18T17:00:01Z",
                "status_code": "OK",
            },
            {
                "id": "U3BhbjoxMjg5MQ==",
                "name": "child-1",
                "context": {"trace_id": TRACE_HEX, "span_id": span_b},
                "parent_id": span_a_lower,
                "span_kind": "LLM",
                "start_time": "2026-12-18T17:00:00Z",
                "end_time": "2026-12-18T17:00:01Z",
                "status_code": "OK",
            },
            {
                "name": "child-no-relay-id",
                "context": {"trace_id": TRACE_HEX, "span_id": span_c_no_id},
                "parent_id": span_a_lower,
                "span_kind": "TOOL",
                "start_time": "2026-12-18T17:00:00Z",
                "end_time": "2026-12-18T17:00:01Z",
                "status_code": "OK",
            },
            {
                "id": "   ",
                "name": "child-blank-relay-id",
                "context": {"trace_id": TRACE_HEX, "span_id": span_d_blank_id},
                "parent_id": span_a_lower,
                "span_kind": "TOOL",
                "start_time": "2026-12-18T17:00:00Z",
                "end_time": "2026-12-18T17:00:01Z",
                "status_code": "OK",
            },
            {
                "id": "U3Bhbjo5OTk5OQ==",
                "name": "foreign-span",
                "context": {"trace_id": FOREIGN_TRACE_HEX, "span_id": foreign_span},
                "span_kind": "CHAIN",
                "start_time": "2026-12-18T17:00:00Z",
                "end_time": "2026-12-18T17:00:01Z",
                "status_code": "OK",
            },
        ]

        def _handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/arize_phoenix_version"):
                return httpx.Response(200, text="22.3.0")
            if path.endswith("/spans/otlpv1"):
                return httpx.Response(
                    200,
                    json={
                        "resourceSpans": [
                            {
                                "scopeSpans": [
                                    {
                                        "spans": [
                                            _to_otlp_span(
                                                SpanTriple(TRACE_HEX, span_a_lower, None),
                                                use_base64=False,
                                            )
                                        ]
                                    }
                                ]
                            }
                        ],
                        "next_cursor": None,
                    },
                )
            if path.endswith("/spans"):
                return httpx.Response(200, json={"data": rest_rows, "next_cursor": None})
            return httpx.Response(404)

        transport = httpx.MockTransport(_handler)
        expected_node_ids = {
            span_a_lower: "U3BhbjoxMjg5MA==",
            span_b: "U3BhbjoxMjg5MQ==",
        }

        for mode in ("httpx", "phoenix_client"):
            res = fetch_phoenix_trace_spans(
                "http://127.0.0.1:6006",
                trace_id=TRACE_HEX,
                limit=10,
                mode=mode,  # type: ignore[arg-type]
                transport=transport,
            )
            assert res.ok is True
            assert len(res.spans) == 4
            assert dict(res.span_node_ids) == expected_node_ids
            assert foreign_span not in res.span_node_ids
            assert span_c_no_id not in res.span_node_ids
            assert span_d_blank_id not in res.span_node_ids

        # Limit truncation in httpx mode does not leak truncated spans into span_node_ids
        res_limited = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=1,
            mode="httpx",
            transport=transport,
        )
        assert res_limited.ok is True
        assert res_limited.truncated_at_limit is True
        assert len(res_limited.spans) == 1
        assert dict(res_limited.span_node_ids) == {span_a_lower: "U3BhbjoxMjg5MA=="}

        # OTLP spans have no Relay Global IDs -> span_node_ids stays empty
        res_otlp = fetch_phoenix_trace_spans(
            "http://127.0.0.1:6006",
            trace_id=TRACE_HEX,
            limit=10,
            mode="httpx_otlpv1",
            transport=transport,
        )
        assert res_otlp.ok is True
        assert res_otlp.span_node_ids == {}

    def test_resolve_phoenix_project_node_id_pagination_and_failures(self) -> None:
        """O-Hotfix-3: resolve_phoenix_project_node_id handles happy path, pagination, and fail-soft errors."""
        # 1) Happy path with /v1/traces base_url stripping + Relay ID passthrough
        seen_urls: list[str] = []

        def _single_page(request: httpx.Request) -> httpx.Response:
            seen_urls.append(str(request.url))
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "UHJvamVjdDox", "name": "default", "description": "Default project"},
                        {"id": "UHJvamVjdDoy", "name": "eval-prod"},
                    ],
                    "next_cursor": None,
                },
            )

        t_single = httpx.MockTransport(_single_page)
        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006/v1/traces/",
                project_name="default",
                transport=t_single,
            )
            == "UHJvamVjdDox"
        )
        assert seen_urls[-1] == "http://127.0.0.1:6006/v1/projects"
        # Caller already passing a Relay Global ID resolves cleanly too
        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="UHJvamVjdDox",
                transport=t_single,
            )
            == "UHJvamVjdDox"
        )
        # Missing project -> None
        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="nonexistent",
                transport=t_single,
            )
            is None
        )

        # 2) Multi-page /v1/projects pagination via next_cursor
        page_cursors: list[str | None] = []

        def _multi_page(request: httpx.Request) -> httpx.Response:
            params = parse_qs(request.url.query.decode("utf-8"))
            cur = params.get("cursor", [None])[0]
            page_cursors.append(cur)
            if cur is None:
                return httpx.Response(
                    200,
                    json={
                        "data": [{"id": "UHJvamVjdDox", "name": "default"}],
                        "next_cursor": "cursor-page-2",
                    },
                )
            if cur == "cursor-page-2":
                return httpx.Response(
                    200,
                    json={
                        "data": [{"id": "UHJvamVjdDoy", "name": "staging"}],
                        "next_cursor": "cursor-page-3",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": [{"id": "UHJvamVjdDoz", "name": "target-project"}],
                    "next_cursor": None,
                },
            )

        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="target-project",
                transport=httpx.MockTransport(_multi_page),
            )
            == "UHJvamVjdDoz"
        )
        assert page_cursors == [None, "cursor-page-2", "cursor-page-3"]

        # 3) Repeated cursor terminates cleanly without spinning
        repeat_calls = 0

        def _loop_cursor(_request: httpx.Request) -> httpx.Response:
            nonlocal repeat_calls
            repeat_calls += 1
            return httpx.Response(
                200,
                json={
                    "data": [{"id": "UHJvamVjdDox", "name": "other"}],
                    "next_cursor": "stuck-cursor",
                },
            )

        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="missing",
                transport=httpx.MockTransport(_loop_cursor),
            )
            is None
        )
        assert repeat_calls == 2

        # 4) Blank inputs & failure modes return None cleanly (never raising!)
        assert (
            resolve_phoenix_project_node_id("http://127.0.0.1:6006", project_name="", transport=t_single)
            is None
        )
        assert (
            resolve_phoenix_project_node_id("http://127.0.0.1:6006", project_name="   ", transport=t_single)
            is None
        )
        assert resolve_phoenix_project_node_id("", project_name="default", transport=t_single) is None
        assert (
            resolve_phoenix_project_node_id(
                "ftp://127.0.0.1:6006", project_name="default", transport=t_single
            )
            is None
        )

        # HTTP 500
        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="default",
                transport=httpx.MockTransport(lambda _r: httpx.Response(500, text="server error")),
            )
            is None
        )

        # HTTP 302 redirect (blocked, Location never followed)
        redirect_hits = 0

        def _redirect_handler(_req: httpx.Request) -> httpx.Response:
            nonlocal redirect_hits
            redirect_hits += 1
            return httpx.Response(302, headers={"Location": "http://127.0.0.1:9999/evil"})

        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="default",
                transport=httpx.MockTransport(_redirect_handler),
            )
            is None
        )
        assert redirect_hits == 1

        # Network ConnectError & Timeout
        def _connect_error(_req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        def _read_timeout(_req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out")

        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="default",
                transport=httpx.MockTransport(_connect_error),
            )
            is None
        )
        assert (
            resolve_phoenix_project_node_id(
                "http://127.0.0.1:6006",
                project_name="default",
                transport=httpx.MockTransport(_read_timeout),
            )
            is None
        )

        # Invalid JSON & malformed JSON shapes
        for bad_resp in (
            httpx.Response(200, text="<html>not json</html>"),
            httpx.Response(200, json=["not-a-dict"]),
            httpx.Response(200, json={"data": "not-a-list"}),
            httpx.Response(200, json={"data": [{"id": "", "name": "default"}]}),
        ):
            assert (
                resolve_phoenix_project_node_id(
                    "http://127.0.0.1:6006",
                    project_name="default",
                    transport=httpx.MockTransport(lambda _r, resp=bad_resp: resp),
                )
                is None
            )

    def test_resolve_phoenix_project_node_id_proxy_and_env_header_firewall(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """O-Hotfix-3: resolve_phoenix_project_node_id ignores env proxies & env headers (0 leaks)."""
        proxy_hits: list[int] = []
        proxy_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        proxy_sock.bind(("127.0.0.1", 0))
        proxy_sock.listen(5)
        proxy_sock.settimeout(0.2)
        proxy_port = proxy_sock.getsockname()[1]
        stop_event = threading.Event()

        def _proxy_trap() -> None:
            while not stop_event.is_set():
                try:
                    conn, _ = proxy_sock.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                proxy_hits.append(1)
                conn.close()

        proxy_thread = threading.Thread(target=_proxy_trap, daemon=True)
        proxy_thread.start()

        seen_headers: list[dict[str, str]] = []

        class _ProjectsHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return None

            def do_GET(self) -> None:
                seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                if urlsplit(self.path).path == "/v1/projects":
                    body = json.dumps(
                        {
                            "data": [{"id": "UHJvamVjdDox", "name": "default"}],
                            "next_cursor": None,
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

        phoenix_srv = HTTPServer(("127.0.0.1", 0), _ProjectsHandler)
        phoenix_port = phoenix_srv.server_address[1]
        phoenix_thread = threading.Thread(target=phoenix_srv.serve_forever, daemon=True)
        phoenix_thread.start()

        env_canary = "CANARY_PROJECT_ENV_HEADER_LEAK"
        monkeypatch.setenv("HTTP_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.setenv("ALL_PROXY", f"http://127.0.0.1:{proxy_port}")
        monkeypatch.setenv("PHOENIX_CLIENT_HEADERS", f"x-env-leak={env_canary}")
        monkeypatch.setenv("PHOENIX_API_KEY", env_canary)
        monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", f"authorization=Bearer {env_canary}")

        try:
            node_id = resolve_phoenix_project_node_id(
                f"http://127.0.0.1:{phoenix_port}",
                project_name="default",
                headers={"Authorization": "Bearer explicit-ok", "X-Disallowed": "drop-me"},
            )
            assert node_id == "UHJvamVjdDox"
        finally:
            stop_event.set()
            proxy_sock.close()
            proxy_thread.join(timeout=2.0)
            phoenix_srv.shutdown()
            phoenix_srv.server_close()
            phoenix_thread.join(timeout=2.0)

        assert proxy_hits == []
        assert len(seen_headers) == 1
        hdrs = seen_headers[0]
        assert env_canary not in json.dumps(hdrs)
        assert "x-env-leak" not in hdrs
        assert "x-disallowed" not in hdrs
        assert hdrs.get("authorization") == "Bearer explicit-ok"

    def test_build_phoenix_trace_url_formatting_and_validation(self) -> None:
        """O-Hotfix-3: build_phoenix_trace_url builds exact Phoenix 22.3.0 Relay trace & span deep links."""
        # Trace URL without span_node_id (also strips /v1/traces and lowercases trace_id)
        assert (
            build_phoenix_trace_url(
                "http://127.0.0.1:6006/v1/traces/",
                project_node_id="UHJvamVjdDox",
                trace_id="588430C759ACCEA0CE47D630BCA6AEB9",
            )
            == "http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/588430c759accea0ce47d630bca6aeb9"
        )

        # Subpath base_url with /v1/traces + empty/whitespace span_node_id ignored
        for empty_span in (None, "", "   "):
            assert (
                build_phoenix_trace_url(
                    "https://phoenix.local/sub/v1/traces",
                    project_node_id="UHJvamVjdDox",
                    trace_id="ABCDEF0123456789ABCDEF0123456789",
                    span_node_id=empty_span,
                )
                == "https://phoenix.local/sub/projects/UHJvamVjdDox/traces/abcdef0123456789abcdef0123456789"
            )

        # Span deep-link URL encodes == -> %3D%3D (and /, + in base64 Relay Global IDs)
        assert (
            build_phoenix_trace_url(
                "http://127.0.0.1:6006",
                project_node_id="UHJvamVjdDox",
                trace_id="588430C759ACCEA0CE47D630BCA6AEB9",
                span_node_id="U3BhbjoxMjg5MA==",
            )
            == "http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/588430c759accea0ce47d630bca6aeb9"
            "?selectedSpanNodeId=U3BhbjoxMjg5MA%3D%3D"
        )
        assert (
            build_phoenix_trace_url(
                "http://127.0.0.1:6006/",
                project_node_id="UHJv/amVjd+Dox==",
                trace_id="a" * 32,
                span_node_id="U3Bh/bj+ox==",
            )
            == f"http://127.0.0.1:6006/projects/UHJv%2FamVjd%2BDox%3D%3D/traces/{'a' * 32}"
            "?selectedSpanNodeId=U3Bh%2Fbj%2Box%3D%3D"
        )

        # Blank or invalid base_url / project_node_id / trace_id raise ValueError
        for bad_base in ("", "   ", "ftp://127.0.0.1:6006", "not-a-url"):
            with pytest.raises(ValueError):
                build_phoenix_trace_url(bad_base, project_node_id="UHJvamVjdDox", trace_id="a" * 32)
        for bad_proj in ("", "   "):
            with pytest.raises(ValueError):
                build_phoenix_trace_url("http://127.0.0.1:6006", project_node_id=bad_proj, trace_id="a" * 32)
        for bad_trace in ("", "   "):
            with pytest.raises(ValueError):
                build_phoenix_trace_url(
                    "http://127.0.0.1:6006", project_node_id="UHJvamVjdDox", trace_id=bad_trace
                )


# ===========================================================================
# 6. Fail-Closed TTFT Header Parser (02.6, 02e, O-02-T09)
# ===========================================================================


class TestTtftHeaderParser:
    def test_valid_ttft_case_insensitive_and_zero_delta(self) -> None:
        attempt_id = make_attempt_correlation_id()
        req_headers = build_ttft_request_headers(attempt_id)
        assert req_headers == {TTFT_HEADER_ATTEMPT_ID: attempt_id}

        m = parse_ttft_response_headers(
            {
                TTFT_HEADER_ATTEMPT_ID.lower(): attempt_id,
                TTFT_HEADER_CLOCK.upper(): TTFT_CANONICAL_CLOCK,
                TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                TTFT_HEADER_START_MONOTONIC_NS.lower(): "1000000000",
                TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS.lower(): "1250500000",
            },
            expected_attempt_id=attempt_id,
            allowed_measurers=(TTFT_CANONICAL_MEASURER,),
        )
        assert m.is_complete is True
        assert m.ttft_ns == 250_500_000
        assert m.start_monotonic_ns == 1_000_000_000
        assert m.first_token_monotonic_ns == 1_250_500_000
        assert m.missing_reason is None

        # Zero delta (first_token == start) is legal and complete
        m_zero = parse_ttft_response_headers(
            {
                TTFT_HEADER_ATTEMPT_ID: attempt_id,
                TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                TTFT_HEADER_START_MONOTONIC_NS: "5000",
                TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "5000",
            },
            expected_attempt_id=attempt_id,
        )
        assert m_zero.is_complete is True
        assert m_zero.ttft_ns == 0
        assert m_zero.missing_reason is None

    @pytest.mark.parametrize(
        ("overrides", "allowed_measurers", "expected_reason"),
        [
            ({TTFT_HEADER_START_MONOTONIC_NS: None}, None, "start_mark_missing"),
            ({TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: None}, None, "first_token_mark_missing"),
            (
                {TTFT_HEADER_START_MONOTONIC_NS: None, TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: None},
                None,
                "both_marks_missing",
            ),
            ({TTFT_HEADER_ATTEMPT_ID: None}, None, "attempt_id_missing"),
            ({TTFT_HEADER_ATTEMPT_ID: "att-different-id"}, None, "attempt_id_mismatch"),
            ({TTFT_HEADER_CLOCK: None}, None, "clock_missing"),
            ({TTFT_HEADER_CLOCK: "wall_utc"}, None, "clock_incompatible"),
            ({TTFT_HEADER_MEASURER: None}, None, "measurer_missing"),
            (
                {TTFT_HEADER_MEASURER: "unknown_engine_v9"},
                (TTFT_CANONICAL_MEASURER,),
                "measurer_unrecognized",
            ),
            ({TTFT_HEADER_START_MONOTONIC_NS: "12.34"}, None, "invalid_timestamp_format"),
            ({TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "-10"}, None, "invalid_timestamp_format"),
            ({TTFT_HEADER_START_MONOTONIC_NS: " 100"}, None, "invalid_timestamp_format"),
            ({TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "0x100"}, None, "invalid_timestamp_format"),
            ({TTFT_HEADER_START_MONOTONIC_NS: "1_000"}, None, "invalid_timestamp_format"),
            (
                {
                    TTFT_HEADER_START_MONOTONIC_NS: "2000",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "1999",
                },
                None,
                "non_monotonic_order",
            ),
        ],
    )
    def test_fail_closed_missing_reasons(
        self,
        overrides: dict[str, str | None],
        allowed_measurers: tuple[str, ...] | None,
        expected_reason: str,
    ) -> None:
        attempt_id = "att-expected-001"
        headers: dict[str, str] = {
            TTFT_HEADER_ATTEMPT_ID: attempt_id,
            TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
            TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
            TTFT_HEADER_START_MONOTONIC_NS: "1000",
            TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "1500",
        }
        for k, v in overrides.items():
            if v is None:
                headers.pop(k, None)
            else:
                headers[k] = v

        result = parse_ttft_response_headers(
            headers,
            expected_attempt_id=attempt_id,
            allowed_measurers=allowed_measurers,
        )
        assert result.is_complete is False
        assert result.ttft_ns is None
        assert result.missing_reason == expected_reason

    def test_safe_span_attributes_ttft_missing_reason_closed_allowlist(self) -> None:
        from stackhand.observability.contracts import TTFT_MISSING_REASONS

        assert len(TTFT_MISSING_REASONS) == 30
        # Both canonical Group O OD-002 codes AND closed Group I technical codes validate cleanly
        for code in sorted(TTFT_MISSING_REASONS):
            attrs = SafeSpanAttributes.model_validate({"stackhand.ttft_missing_reason": code})
            assert attrs.to_otel_dict()["stackhand.ttft_missing_reason"] == code

        # Arbitrary strings, free text, and secret canaries remain strictly rejected
        for forbidden in (
            "arbitrary_reason",
            "free text error message",
            "CANARY_SECRET_TOKEN_999",
            "192.0.2.10",
            "-----BEGIN OPENSSH PRIVATE KEY-----",
            "",
        ):
            with pytest.raises(ValidationError):
                SafeSpanAttributes.model_validate({"stackhand.ttft_missing_reason": forbidden})

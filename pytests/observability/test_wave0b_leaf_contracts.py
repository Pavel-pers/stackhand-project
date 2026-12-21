"""Wave 0B unit tests for Group O leaf contracts (BK-08, BK-07, BK-03, BK-12).

Covers:
- BK-08: Pure-stdlib client-safe ``stackhand.observability.redaction`` (import firewall,
  ``assert_no_secrets``, ``redact_secrets``, ``scrub_secret_text``, ``scrub_private_keys_value``,
  and Tier-2 reuse in ``safe_log``, ``replay_bundle``, and ``failures``).
- BK-07: Canonical duplicate-header-aware ``stackhand.observability.ttft`` supporting both
  ``reason_style="observability"`` and ``reason_style="inference"`` with exact parity.
- BK-03: Real mounted FastAPI route templates in ``safe_log._UVICORN_ROUTE_PATTERNS`` with
  safe placeholder folding and removal of stale ``/sandbox/*`` and ``/ops/*`` entries.
- BK-12: ``DEFAULT_PHOENIX_PROJECT`` export and public ``normalize_phoenix_base_url``.
"""

from __future__ import annotations

import ast
import inspect
import io
import json
import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretBytes, SecretStr

import stackhand.observability as obs
from stackhand.app.servers import TransportCredentials
from stackhand.inference.types import (
    DEFAULT_TTFT_MEASURER as INF_DEFAULT_TTFT_MEASURER,
)
from stackhand.inference.types import (
    EXPECTED_TTFT_CLOCK as INF_EXPECTED_TTFT_CLOCK,
)
from stackhand.inference.types import (
    EXPECTED_TTFT_MEASURER_PREFIX as INF_EXPECTED_TTFT_MEASURER_PREFIX,
)
from stackhand.inference.types import (
    parse_ttft_response_headers as inf_parse_ttft_response_headers,
)
from stackhand.observability import contracts, phoenix, redaction
from stackhand.observability.contracts import (
    DEFAULT_PHOENIX_PROJECT,
    TTFT_CANONICAL_CLOCK,
    TTFT_CANONICAL_MEASURER,
    TTFT_CANONICAL_MEASURER_PREFIX,
    TTFT_HEADER_ATTEMPT_ID,
    TTFT_HEADER_CLOCK,
    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS,
    TTFT_HEADER_MEASURER,
    TTFT_HEADER_START_MONOTONIC_NS,
    ReplaySentinelCredentials,
)
from stackhand.observability.failures import sanitize_public_prose_for_markdown
from stackhand.observability.phoenix import (
    _normalize_phoenix_base_url,
    fetch_phoenix_trace_spans,
    normalize_phoenix_base_url,
    resolve_phoenix_project_node_id,
    verify_phoenix_span_exists,
)
from stackhand.observability.redaction import (
    FORBIDDEN_SECRET_KEYS,
    PEM_OR_OPENSSH_RE,
    PRIVATE_KEY_FIELD_NAMES,
    SSH_PUBLIC_KEY_RE,
    SecretLeakageError,
    assert_no_secrets,
    redact_secrets,
    scrub_private_keys_value,
    scrub_secret_text,
)
from stackhand.observability.replay_bundle import _find_bundle_secret_violation
from stackhand.observability.safe_log import (
    SafeJsonLoggingFilter,
    SafeJsonPassthroughFormatter,
    contains_secret_or_forbidden_material,
)
from stackhand.observability.ttft import (
    EXPECTED_TTFT_MEASURER_PREFIX,
    TtftMeasurement,
    parse_ttft_response_headers,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXED_UTC = "2026-12-21T20:45:00.000000Z"

_BODY_LINE_1 = "b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW"
_BODY_LINE_2 = "QyNTUxOQAAACB1n3r8CanaryBodyLineTwo1234567890ABCDEFGHijklmnop"
_MULTI_LINE_OPENSSH_KEY = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    f"{_BODY_LINE_1}\n"
    f"{_BODY_LINE_2}\n"
    "-----END OPENSSH PRIVATE KEY-----"
)


class _CustomSecretWrapper:
    def __init__(self, value: str) -> None:
        self._value = value

    def get_secret_value(self) -> str:
        return self._value


@contextmanager
def _captured_uvicorn_access_logger() -> Iterator[tuple[logging.Logger, io.StringIO]]:
    buf = io.StringIO()
    logger = logging.getLogger("uvicorn.access")
    saved_handlers = list(logger.handlers)
    saved_filters = list(logger.filters)
    saved_level = logger.level
    saved_propagate = logger.propagate
    handler = logging.StreamHandler(buf)
    handler.addFilter(SafeJsonLoggingFilter(env="eval", clock_utc=lambda: FIXED_UTC))
    handler.setFormatter(SafeJsonPassthroughFormatter(env="eval", clock_utc=lambda: FIXED_UTC))
    try:
        logger.handlers[:] = [handler]
        logger.filters[:] = []
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        yield logger, buf
    finally:
        logger.handlers[:] = saved_handlers
        logger.filters[:] = saved_filters
        logger.setLevel(saved_level)
        logger.propagate = saved_propagate


# ===========================================================================
# BK-08: Canonical Tier-1 Redaction & Client Import Firewall
# ===========================================================================


class TestRedactionLeafModule:
    def test_redaction_pure_stdlib_client_import_firewall(self) -> None:
        """``redaction.py`` uses ONLY Python stdlib; importing ``observability`` keeps firewall green."""
        # 1. AST verification: every top-level / nested import in redaction.py is pure stdlib.
        redaction_path = REPO_ROOT / "stackhand" / "observability" / "redaction.py"
        tree = ast.parse(redaction_path.read_text(encoding="utf-8"))
        imported_roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_roots.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                imported_roots.add(node.module.split(".")[0])
        non_stdlib = sorted(m for m in imported_roots if m not in sys.stdlib_module_names)
        assert not non_stdlib, f"redaction.py imports non-stdlib modules: {non_stdlib}"

        # 2. Standalone subprocess load of redaction.py pulls ZERO third-party / OTel / DB modules.
        standalone_code = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('_redaction_iso', {str(redaction_path)!r})\n"
            "assert spec is not None and spec.loader is not None\n"
            "mod = importlib.util.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n"
            "forbidden = (\n"
            "    'pydantic', 'sqlalchemy', 'httpx', 'openinference', 'phoenix',\n"
            "    'opentelemetry', 'markdown_it', 'stackhand',\n"
            ")\n"
            "leaked = [\n"
            "    m for m in sys.modules\n"
            "    if any(m == pref or m.startswith(pref + '.') for pref in forbidden)\n"
            "]\n"
            "assert not leaked, f'Standalone redaction.py leaked modules: {leaked}'\n"
            "print('OK')\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT)
        proc_standalone = subprocess.run(
            [sys.executable, "-c", standalone_code],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15.0,
        )
        assert proc_standalone.returncode == 0, (
            f"stderr={proc_standalone.stderr!r} stdout={proc_standalone.stdout!r}"
        )
        assert proc_standalone.stdout.strip() == "OK"

        # 3. Package import of stackhand.observability + redaction preserves client import firewall.
        pkg_code = (
            "import sys\n"
            "import stackhand.observability\n"
            "import stackhand.observability.redaction\n"
            "forbidden = (\n"
            "    'sqlalchemy', 'httpx', 'openinference', 'phoenix',\n"
            "    'opentelemetry', 'markdown_it', 'stackhand.app',\n"
            "    'stackhand.eval', 'stackhand.inference',\n"
            ")\n"
            "leaked = [\n"
            "    m for m in sys.modules\n"
            "    if any(m == pref or m.startswith(pref + '.') for pref in forbidden)\n"
            "]\n"
            "assert not leaked, f'Client import firewall breached: {leaked}'\n"
            "print('OK')\n"
        )
        proc_pkg = subprocess.run(
            [sys.executable, "-c", pkg_code],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15.0,
        )
        assert proc_pkg.returncode == 0, f"stderr={proc_pkg.stderr!r} stdout={proc_pkg.stdout!r}"
        assert proc_pkg.stdout.strip() == "OK"

    def test_redaction_exports_and_constants(self) -> None:
        assert obs.PEM_OR_OPENSSH_RE is PEM_OR_OPENSSH_RE
        assert obs.SSH_PUBLIC_KEY_RE is SSH_PUBLIC_KEY_RE
        assert obs.PRIVATE_KEY_FIELD_NAMES is PRIVATE_KEY_FIELD_NAMES
        assert obs.FORBIDDEN_SECRET_KEYS is FORBIDDEN_SECRET_KEYS
        assert obs.SecretLeakageError is SecretLeakageError
        assert obs.assert_no_secrets is assert_no_secrets
        assert obs.redact_secrets is redact_secrets
        assert obs.scrub_secret_text is scrub_secret_text
        assert obs.scrub_private_keys_value is scrub_private_keys_value
        assert issubclass(SecretLeakageError, ValueError)

    def test_assert_no_secrets_rejects_objects_keys_and_case_insensitive_openssh(self) -> None:
        creds = TransportCredentials(ip="192.0.2.10", user="ops", _ssh_key=SecretStr("SECRET"))
        bad_payloads: list[Any] = [
            SecretStr("top-secret"),
            SecretBytes(b"top-secret"),
            creds,
            _CustomSecretWrapper("secret"),
            {"ssh_key": "x"},
            {"conn-ssh-key": "x"},
            {"conn.ssh.key": "x"},
            {"nested": {"PRIVATE_KEY": "x"}},
            {"phoenix_api_key": "x"},
            {"X-Phoenix-API-Key": "x"},
            {"detail": _MULTI_LINE_OPENSSH_KEY},
            {"detail": _MULTI_LINE_OPENSSH_KEY.lower()},
            {"detail": "truncated -----begin rsa private key-----\nabcdef123456"},
            {"detail": "bare openssh private key marker"},
            {"detail": "stray -----END EC PRIVATE KEY-----"},
            {"raw_bytes": b"-----begin openssh private key-----\nabc"},
            {"-----BEGIN OPENSSH PRIVATE KEY-----": "ok"},
            ["safe", {"list_nested": "OPENSSH PRIVATE KEY"}],
        ]
        for payload in bad_payloads:
            with pytest.raises(SecretLeakageError):
                assert_no_secrets(payload)

        # Custom error_cls hook for Wave 1 JournalValidationError subclasses
        class _CustomJournalSecretError(ValueError):
            pass

        with pytest.raises(_CustomJournalSecretError):
            assert_no_secrets({"ssh_key": "x"}, error_cls=_CustomJournalSecretError)

        # Tier-1 allows benign technical journal fields including SSH public keys and ReplaySentinelCredentials
        assert_no_secrets(
            {
                "prompt": "Check CPU on 10.0.1.11",
                "authorized_keys": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockPublicKeyPayload1234567890 admin@host",
                "sentinel": ReplaySentinelCredentials(),
                "tokens": 42,
                "flag": True,
                "empty": None,
                "raw": b"plain utf-8 bytes",
            }
        )

    def test_redact_secrets_guarantees_assert_no_secrets_invariant(self) -> None:
        creds = TransportCredentials(ip="192.0.2.10", user="ops", _ssh_key=SecretStr("SECRET"))
        dirty = {
            "ssh_key": "drop-me",
            "conn-ssh-key": "drop-me-too",
            "phoenix_api_key": "drop-phoenix",
            "secret_obj": SecretStr("secret-val"),
            "creds_obj": creds,
            "pem_upper": f"before {_MULTI_LINE_OPENSSH_KEY} after",
            "pem_lower": f"before {_MULTI_LINE_OPENSSH_KEY.lower()} after",
            "pem_trunc": f"err: -----begin rsa private key-----\n{_BODY_LINE_1}",
            "bare_openssh": "found openssh private key header",
            "bytes_pem": b"prefix -----BEGIN PRIVATE KEY-----\nabc",
            "-----BEGIN OPENSSH PRIVATE KEY-----": "value-kept-with-scrubbed-key",
            "nested": [{"private.key": "drop", "keep": "10.0.1.11"}],
            "pub_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockPublicKeyPayload1234567890",
        }
        cleaned = redact_secrets(dirty)
        assert_no_secrets(cleaned)
        assert "ssh_key" not in cleaned
        assert "conn-ssh-key" not in cleaned
        assert "phoenix_api_key" not in cleaned
        assert cleaned["secret_obj"] == "[REDACTED]"
        assert cleaned["creds_obj"] == "[REDACTED]"
        assert cleaned["pem_upper"] == "before [REDACTED_PRIVATE_KEY] after"
        assert cleaned["pem_lower"] == "before [REDACTED_PRIVATE_KEY] after"
        assert cleaned["pem_trunc"] == "err: [REDACTED_PRIVATE_KEY]"
        assert cleaned["bare_openssh"] == "found [REDACTED_PRIVATE_KEY] header"
        assert cleaned["bytes_pem"] == b"prefix [REDACTED_PRIVATE_KEY]"
        assert "-----BEGIN OPENSSH PRIVATE KEY-----" not in cleaned
        assert "[REDACTED_PRIVATE_KEY]" not in cleaned
        assert cleaned["nested"] == [{"keep": "10.0.1.11"}]
        assert cleaned["pub_key"].startswith("ssh-ed25519 ")

    def test_scrub_secret_text_pem_case_insensitive_and_raw_fragments(self) -> None:
        raw_fragment = f"parse error near {_BODY_LINE_1} and {_BODY_LINE_2} on 10.0.0.1"
        cleaned = scrub_secret_text(raw_fragment, raw_secret=_MULTI_LINE_OPENSSH_KEY)
        assert _BODY_LINE_1 not in cleaned
        assert _BODY_LINE_2 not in cleaned
        assert "[REDACTED]" in cleaned
        assert "on 10.0.0.1" in cleaned

        crlf_key = _MULTI_LINE_OPENSSH_KEY.replace("\n", "\r\n") + "\r\n"
        assert scrub_secret_text(f"leaked={_BODY_LINE_2}", raw_secret=crlf_key) == "leaked=[REDACTED]"

        assert scrub_secret_text(f"prefix {_MULTI_LINE_OPENSSH_KEY.lower()} suffix") == (
            "prefix [REDACTED_PRIVATE_KEY] suffix"
        )
        assert scrub_secret_text("marker openssh private key here") == (
            "marker [REDACTED_PRIVATE_KEY] here"
        )
        assert scrub_secret_text("token=abc123 leaked", raw_secret="abc123\n") == "token=[REDACTED] leaked"

    def test_scrub_private_keys_value_preserves_operator_fields_and_keys(self) -> None:
        creds = TransportCredentials(ip="10.0.1.11", user="ops", _ssh_key=SecretStr("SECRET"))
        payload = {
            "prompt": "Check nginx on 10.0.1.11",
            "thinking": "Inspecting /etc/nginx/nginx.conf",
            "conn_ip": "10.0.1.11",
            "ssh_key": "raw-secret-value",
            "conn.ssh.key": "raw-secret-value-2",
            "creds": creds,
            "secret": SecretStr("abc"),
            "error": f"bad key: {_MULTI_LINE_OPENSSH_KEY.lower()} end",
            "bare": "oops OPENSSH PRIVATE KEY",
            "nested": ({"private_key": "hidden", "wire_str": '{"ok":true}'},),
        }
        cleaned = scrub_private_keys_value(payload)
        assert cleaned["prompt"] == "Check nginx on 10.0.1.11"
        assert cleaned["thinking"] == "Inspecting /etc/nginx/nginx.conf"
        assert cleaned["conn_ip"] == "10.0.1.11"
        assert cleaned["ssh_key"] == "[REDACTED_PRIVATE_KEY]"
        assert cleaned["conn.ssh.key"] == "[REDACTED_PRIVATE_KEY]"
        assert cleaned["creds"] == "[REDACTED_PRIVATE_KEY]"
        assert cleaned["secret"] == "[REDACTED_PRIVATE_KEY]"
        assert cleaned["error"] == "bad key: [REDACTED_PRIVATE_KEY] end"
        assert cleaned["bare"] == "oops [REDACTED_PRIVATE_KEY]"
        assert cleaned["nested"] == [{"private_key": "[REDACTED_PRIVATE_KEY]", "wire_str": '{"ok":true}'}]

    def test_tier2_modules_reuse_redaction_without_weakening_guards(self) -> None:
        # Tier-2 safe_log still enforces PII/IPv4/SSH-pubkey/Bearer minimization
        assert contains_secret_or_forbidden_material({"prompt": "hi"}) is True
        assert contains_secret_or_forbidden_material({"msg": "10.0.1.11"}) is True
        assert contains_secret_or_forbidden_material({"msg": "openssh private key"}) is True
        assert contains_secret_or_forbidden_material(
            {"msg": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockPublicKeyPayload1234567890"}
        ) is True
        assert contains_secret_or_forbidden_material(
            {"msg": "custom-secret-fragment-999"},
            raw_secrets=("line1\ncustom-secret-fragment-999\n",),
        ) is True

        # Tier-2 replay_bundle allows ReplaySentinelCredentials but rejects SecretStr/OpenSSH/SSH-pubkey
        assert _find_bundle_secret_violation({"creds": ReplaySentinelCredentials()}) is None
        assert _find_bundle_secret_violation({"creds": SecretStr("x")}) is not None
        assert _find_bundle_secret_violation({"detail": "openssh private key"}) is not None
        assert _find_bundle_secret_violation({"conn.ssh.key": "abc"}) is not None
        assert (
            _find_bundle_secret_violation(
                {"detail": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockPublicKeyPayload1234567890"}
            )
            is not None
        )

        # Tier-2 failures prose sanitization preserves versions & strips PEM/SSH-pubkey/IPs
        prose = (
            "Host 10.0.1.11 ran 0.40.21 with openssh private key and "
            "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMockPublicKeyPayload1234567890 ops@host"
        )
        sanitized = sanitize_public_prose_for_markdown(prose)
        assert "10.0.1.11" not in sanitized
        assert "openssh private key" not in sanitized.lower()
        assert "AAAAC3NzaC1lZDI1NTE5" not in sanitized
        assert "0.40.21" in sanitized
        assert redaction.PEM_OR_OPENSSH_RE.search(sanitized) is None


# ===========================================================================
# BK-07: Canonical Duplicate-Aware TTFT Header Parser
# ===========================================================================


def _make_valid_ttft_headers(
    attempt_id: str = "att-001",
    *,
    start_ns: str = "1000",
    first_ns: str = "1500",
    clock: str = TTFT_CANONICAL_CLOCK,
    measurer: str = TTFT_CANONICAL_MEASURER,
) -> dict[str, str]:
    return {
        TTFT_HEADER_ATTEMPT_ID: attempt_id,
        TTFT_HEADER_START_MONOTONIC_NS: start_ns,
        TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: first_ns,
        TTFT_HEADER_CLOCK: clock,
        TTFT_HEADER_MEASURER: measurer,
    }


class TestCanonicalTtftConsolidation:
    def test_ttft_measurement_defaults_and_measurer_prefix(self) -> None:
        empty = TtftMeasurement()
        assert empty.attempt_id is None
        assert empty.ttft_ns is None
        assert empty.missing_reason is None
        assert empty.is_complete is False

        scripted = TtftMeasurement(attempt_id="att-scripted", missing_reason="scripted_attempt")
        assert scripted.attempt_id == "att-scripted"
        assert scripted.missing_reason == "scripted_attempt"
        assert scripted.start_monotonic_ns is None
        assert scripted.is_complete is False

        assert EXPECTED_TTFT_MEASURER_PREFIX == "ollama_"
        assert TTFT_CANONICAL_MEASURER_PREFIX == "ollama_"
        assert obs.EXPECTED_TTFT_MEASURER_PREFIX == "ollama_"
        assert EXPECTED_TTFT_MEASURER_PREFIX == INF_EXPECTED_TTFT_MEASURER_PREFIX
        assert TTFT_CANONICAL_CLOCK == INF_EXPECTED_TTFT_CLOCK
        assert TTFT_CANONICAL_MEASURER == INF_DEFAULT_TTFT_MEASURER

    @pytest.mark.parametrize(
        ("dup_header", "dup_value", "expected_obs_reason", "expected_inf_reason"),
        [
            (TTFT_HEADER_ATTEMPT_ID, "att-2", "attempt_id_mismatch", "attempt_id_mismatch"),
            (TTFT_HEADER_CLOCK, TTFT_CANONICAL_CLOCK, "clock_incompatible", "incompatible_clock"),
            (TTFT_HEADER_MEASURER, TTFT_CANONICAL_MEASURER, "measurer_unrecognized", "missing_measurer"),
            (TTFT_HEADER_START_MONOTONIC_NS, "1001", "invalid_timestamp_format", "malformed_start_mark"),
            (
                TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS,
                "1501",
                "invalid_timestamp_format",
                "malformed_first_token_mark",
            ),
        ],
    )
    def test_duplicate_http_headers_rejected_in_httpx_and_case_variant_dicts(
        self,
        dup_header: str,
        dup_value: str,
        expected_obs_reason: str,
        expected_inf_reason: str,
    ) -> None:
        base_items = list(_make_valid_ttft_headers("att-1").items())
        httpx_headers = httpx.Headers([*base_items, (dup_header, dup_value)])

        res_obs = parse_ttft_response_headers(
            httpx_headers,
            expected_attempt_id="att-1",
            reason_style="observability",
        )
        assert res_obs.is_complete is False
        assert res_obs.ttft_ns is None
        assert res_obs.missing_reason == expected_obs_reason

        res_inf = parse_ttft_response_headers(
            httpx_headers,
            expected_attempt_id="att-1",
            reason_style="inference",
        )
        assert res_inf.is_complete is False
        assert res_inf.ttft_ns is None
        assert res_inf.missing_reason == expected_inf_reason

        # Case-variant duplicate keys inside a plain Python dict must ALSO be rejected
        dict_with_dup = _make_valid_ttft_headers("att-1")
        dict_with_dup[dup_header.lower()] = dup_value
        res_obs_dict = parse_ttft_response_headers(
            dict_with_dup,
            expected_attempt_id="att-1",
            reason_style="observability",
        )
        assert res_obs_dict.ttft_ns is None
        assert res_obs_dict.missing_reason == expected_obs_reason

        res_inf_dict = parse_ttft_response_headers(
            dict_with_dup,
            expected_attempt_id="att-1",
            reason_style="inference",
        )
        assert res_inf_dict.ttft_ns is None
        assert res_inf_dict.missing_reason == expected_inf_reason

    @pytest.mark.parametrize(
        ("headers_obj", "expected_reason"),
        [
            (_make_valid_ttft_headers("att-1"), None),
            ({}, "missing_headers"),
            (
                {
                    TTFT_HEADER_START_MONOTONIC_NS: "1000",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "1500",
                    TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                },
                "missing_attempt_id",
            ),
            (_make_valid_ttft_headers("att-wrong"), "attempt_id_mismatch"),
            (
                {
                    TTFT_HEADER_ATTEMPT_ID: "att-1",
                    TTFT_HEADER_START_MONOTONIC_NS: "1000",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "1500",
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                },
                "missing_clock",
            ),
            (_make_valid_ttft_headers("att-1", clock="wall_clock_utc"), "incompatible_clock"),
            (
                {
                    TTFT_HEADER_ATTEMPT_ID: "att-1",
                    TTFT_HEADER_START_MONOTONIC_NS: "1000",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "1500",
                    TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                },
                "missing_measurer",
            ),
            (
                {
                    TTFT_HEADER_ATTEMPT_ID: "att-1",
                    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS: "1500",
                    TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                },
                "missing_start_mark",
            ),
            (
                {
                    TTFT_HEADER_ATTEMPT_ID: "att-1",
                    TTFT_HEADER_START_MONOTONIC_NS: "1000",
                    TTFT_HEADER_CLOCK: TTFT_CANONICAL_CLOCK,
                    TTFT_HEADER_MEASURER: TTFT_CANONICAL_MEASURER,
                },
                "missing_first_token_mark",
            ),
            (_make_valid_ttft_headers("att-1", start_ns="2000", first_ns="1999"), "non_monotonic_order"),
            (_make_valid_ttft_headers("att-1", start_ns="-100"), "malformed_start_mark"),
            (_make_valid_ttft_headers("att-1", start_ns="0"), "malformed_start_mark"),
            (_make_valid_ttft_headers("att-1", start_ns="123.45"), "malformed_start_mark"),
            (_make_valid_ttft_headers("att-1", first_ns="-5"), "malformed_first_token_mark"),
            (_make_valid_ttft_headers("att-1", first_ns="0"), "malformed_first_token_mark"),
            (_make_valid_ttft_headers("att-1", first_ns="not-a-number"), "malformed_first_token_mark"),
            (
                httpx.Headers(
                    [
                        (TTFT_HEADER_ATTEMPT_ID, "att-1"),
                        (TTFT_HEADER_ATTEMPT_ID, "att-2"),
                        (TTFT_HEADER_START_MONOTONIC_NS, "1000"),
                        (TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS, "2000"),
                        (TTFT_HEADER_CLOCK, TTFT_CANONICAL_CLOCK),
                        (TTFT_HEADER_MEASURER, TTFT_CANONICAL_MEASURER),
                    ]
                ),
                "attempt_id_mismatch",
            ),
        ],
    )
    def test_inference_style_exact_field_parity_with_inference_types(
        self,
        headers_obj: Any,
        expected_reason: str | None,
    ) -> None:
        obs_res = parse_ttft_response_headers(
            headers_obj,
            expected_attempt_id="att-1",
            reason_style="inference",
        )
        inf_res = inf_parse_ttft_response_headers(headers_obj, expected_attempt_id="att-1")

        assert obs_res.missing_reason == expected_reason
        assert (
            obs_res.attempt_id,
            obs_res.start_monotonic_ns,
            obs_res.first_token_monotonic_ns,
            obs_res.ttft_ns,
            obs_res.clock,
            obs_res.measurer,
            obs_res.missing_reason,
        ) == (
            inf_res.attempt_id,
            inf_res.start_monotonic_ns,
            inf_res.first_token_monotonic_ns,
            inf_res.ttft_ns,
            inf_res.clock,
            inf_res.measurer,
            inf_res.missing_reason,
        )

    def test_required_measurer_prefix_and_invalid_reason_style(self) -> None:
        good_headers = _make_valid_ttft_headers("att-1", measurer="ollama_0.40.21_custom")
        bad_headers = _make_valid_ttft_headers("att-1", measurer="vllm_0.9.0")

        ok_obs = parse_ttft_response_headers(
            good_headers,
            expected_attempt_id="att-1",
            required_measurer_prefix=EXPECTED_TTFT_MEASURER_PREFIX,
        )
        assert ok_obs.is_complete is True
        assert ok_obs.ttft_ns == 500

        bad_obs = parse_ttft_response_headers(
            bad_headers,
            expected_attempt_id="att-1",
            required_measurer_prefix=EXPECTED_TTFT_MEASURER_PREFIX,
        )
        assert bad_obs.ttft_ns is None
        assert bad_obs.missing_reason == "measurer_unrecognized"

        bad_inf = parse_ttft_response_headers(
            bad_headers,
            expected_attempt_id="att-1",
            required_measurer_prefix=EXPECTED_TTFT_MEASURER_PREFIX,
            reason_style="inference",
        )
        assert bad_inf.ttft_ns is None
        assert bad_inf.missing_reason == "unrecognized_measurer"

        with pytest.raises(ValueError):
            parse_ttft_response_headers(
                good_headers,
                expected_attempt_id="att-1",
                reason_style="unknown",  # type: ignore[arg-type]
            )


# ===========================================================================
# BK-03: Real Mounted Routes in Uvicorn Access Projection
# ===========================================================================


class TestUvicornMountedRouteTemplates:
    @pytest.mark.parametrize(
        ("method", "raw_path", "expected_route"),
        [
            ("GET", "/internal/sandbox/status?secret=CANARY_Q", "/internal/sandbox/status"),
            ("POST", "/internal/sandbox/reset?token=CANARY_Q", "/internal/sandbox/reset"),
            ("GET", "/api/operator/overview?api_key=CANARY_Q", "/api/operator/overview"),
            ("GET", "/api/operator/requests?limit=25&secret=CANARY_Q", "/api/operator/requests"),
            (
                "GET",
                "/api/operator/traces/a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4?token=CANARY_Q",
                "/api/operator/traces/{trace_id}",
            ),
            (
                "GET",
                "/api/operator/traces/local-0123456789abcdef0123456789abcdef",
                "/api/operator/traces/{trace_id}",
            ),
            ("GET", "/operator?secret=CANARY_Q", "/operator"),
            ("GET", "/operator/?secret=CANARY_Q", "/operator"),
            ("GET", "/operator/requests?secret=CANARY_Q", "/operator/{subpath}"),
            (
                "GET",
                "/operator/traces/a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4?secret=CANARY_Q",
                "/operator/{subpath}",
            ),
            ("GET", "/favicon.ico?v=CANARY_Q", "/favicon.ico"),
        ],
    )
    def test_real_mounted_routes_fold_safely_without_leaking_ids_or_queries(
        self,
        method: str,
        raw_path: str,
        expected_route: str,
    ) -> None:
        canary_ip = "198.51.100.77"
        with _captured_uvicorn_access_logger() as (uv_access, buf):
            uv_access.info(
                '%s - "%s %s HTTP/%s" %d',
                (canary_ip, 55123),
                method,
                raw_path,
                "1.1",
                200,
            )
            raw_output = buf.getvalue()
        assert canary_ip not in raw_output
        assert "CANARY_Q" not in raw_output
        assert "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4" not in raw_output
        assert "local-0123456789abcdef0123456789abcdef" not in raw_output

        lines = [json.loads(line) for line in raw_output.splitlines() if line.strip()]
        assert len(lines) == 1
        assert lines[0]["event"] == "http.access"
        assert lines[0]["http_method"] == method
        assert lines[0]["http_route"] == expected_route
        assert lines[0]["http_status"] == 200
        assert "reason_code" not in lines[0]

    @pytest.mark.parametrize(
        "stale_path",
        [
            "/sandbox/status",
            "/sandbox/reset",
            "/ops/health",
            "/api/operator/traces/a1b2/extra",
        ],
    )
    def test_stale_unmounted_routes_are_omitted(self, stale_path: str) -> None:
        with _captured_uvicorn_access_logger() as (uv_access, buf):
            uv_access.info(
                '%s - "%s %s HTTP/%s" %d',
                ("198.51.100.77", 55123),
                "GET",
                stale_path,
                "1.1",
                404,
            )
            raw_output = buf.getvalue()
        lines = [json.loads(line) for line in raw_output.splitlines() if line.strip()]
        assert len(lines) == 1
        assert lines[0]["event"] == "http.access"
        assert "http_route" not in lines[0]
        assert lines[0]["reason_code"] == "route_omitted"


# ===========================================================================
# BK-12: DEFAULT_PHOENIX_PROJECT & Public normalize_phoenix_base_url
# ===========================================================================


class TestPhoenixLeafContracts:
    def test_default_phoenix_project_exported_and_used_as_default(self) -> None:
        assert DEFAULT_PHOENIX_PROJECT == "default"
        assert contracts.DEFAULT_PHOENIX_PROJECT == "default"
        assert obs.DEFAULT_PHOENIX_PROJECT == "default"
        assert phoenix.DEFAULT_PHOENIX_PROJECT == "default"

        assert (
            inspect.signature(fetch_phoenix_trace_spans).parameters["project_identifier"].default
            == DEFAULT_PHOENIX_PROJECT
        )
        assert (
            inspect.signature(verify_phoenix_span_exists).parameters["project_identifier"].default
            == DEFAULT_PHOENIX_PROJECT
        )
        assert (
            inspect.signature(resolve_phoenix_project_node_id).parameters["project_name"].default
            == DEFAULT_PHOENIX_PROJECT
        )

    def test_normalize_phoenix_base_url_public_and_alias(self) -> None:
        assert _normalize_phoenix_base_url is normalize_phoenix_base_url
        assert normalize_phoenix_base_url("http://127.0.0.1:6006") == "http://127.0.0.1:6006"
        assert normalize_phoenix_base_url("  http://127.0.0.1:6006/  ") == "http://127.0.0.1:6006"
        assert normalize_phoenix_base_url("http://127.0.0.1:6006/v1/traces") == "http://127.0.0.1:6006"
        assert normalize_phoenix_base_url("http://127.0.0.1:6006/v1/traces/") == "http://127.0.0.1:6006"
        assert (
            normalize_phoenix_base_url("https://phoenix.local:8443/sub/v1/traces/")
            == "https://phoenix.local:8443/sub"
        )
        for bad in ("", "   ", "ftp://127.0.0.1:6006", "http://", "not-a-url"):
            with pytest.raises(ValueError):
                normalize_phoenix_base_url(bad)

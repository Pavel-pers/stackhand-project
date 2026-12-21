"""O-02 (02.6 / 02e): Fail-closed TTFT HTTP header correlation and monotonic-clock parser.

Designed to work with non-streaming ``POST /api/chat`` (``stream=false``):
- Caller attaches ``X-Stackhand-Attempt-Id`` via ``build_ttft_request_headers``.
- Instrumented stand Ollama returns start & first-token ``CLOCK_MONOTONIC`` nanosecond marks,
  clock identifier, measurer identifier, and echoed attempt ID.
- Any missing, duplicated, mismatched, incompatible, unparseable, or non-monotonic mark yields
  ``ttft_ns=None`` with an explicit ``TtftMissingReason`` — TTFT is NEVER fabricated.

Supports both canonical observability (``reason_style="observability"``) and Group I inference
(``reason_style="inference"``) diagnostic reason vocabularies through a single duplicate-aware
header parser so ``stackhand.inference.types`` can delegate cleanly without maintaining a second
parser implementation.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from stackhand.observability.contracts import (
    TTFT_CANONICAL_CLOCK,
    TTFT_CANONICAL_MEASURER_PREFIX,
    TTFT_HEADER_ATTEMPT_ID,
    TTFT_HEADER_CLOCK,
    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS,
    TTFT_HEADER_MEASURER,
    TTFT_HEADER_START_MONOTONIC_NS,
    TtftMissingReason,
    is_safe_technical_id,
)

EXPECTED_TTFT_MEASURER_PREFIX: str = TTFT_CANONICAL_MEASURER_PREFIX
TtftReasonStyle = Literal["observability", "inference"]

_NON_NEG_INT_RE = re.compile(r"^[0-9]+$")


@dataclass(frozen=True)
class TtftMeasurement:
    """Validated or fail-closed missing TTFT measurement for one physical model attempt.

    ``ttft_ns`` is populated ONLY when both monotonic marks, echoed ``attempt_id``, clock source,
    measurer identifier, and non-decreasing order are strictly verified. Never substitutes
    ``prompt_eval_duration``, ``total_duration``, or HTTP first-byte latency.
    """

    attempt_id: str | None = None
    start_monotonic_ns: int | None = None
    first_token_monotonic_ns: int | None = None
    ttft_ns: int | None = None
    clock: str | None = None
    measurer: str | None = None
    missing_reason: TtftMissingReason | None = None

    @property
    def is_complete(self) -> bool:
        """True iff both marks, correlation ID, clock, and measurer passed strict validation."""
        return self.ttft_ns is not None and self.missing_reason is None


def make_attempt_correlation_id() -> str:
    """Generate an opaque per-attempt correlation token for ``X-Stackhand-Attempt-Id``."""
    return f"att-{uuid4().hex}"


def build_ttft_request_headers(attempt_id: str) -> dict[str, str]:
    """Build outbound request header binding one physical POST to ``attempt_id``."""
    if not is_safe_technical_id(attempt_id):
        raise ValueError("attempt_id must be a safe non-empty technical identifier.")
    return {TTFT_HEADER_ATTEMPT_ID: attempt_id}


def _lookup_header_ci(
    headers: Mapping[str, str],
    header_name: str,
    *,
    strip_value: bool = False,
) -> tuple[bool, str | None, bool]:
    """Case-insensitive header lookup returning ``(present, value, duplicated)``.

    Uses ``headers.get_list(header_name)`` when available (e.g. ``httpx.Headers``) so duplicate
    HTTP response headers on the wire are strictly detected and rejected, and also detects
    case-variant duplicate keys in plain Python ``Mapping`` objects.
    """
    get_list = getattr(headers, "get_list", None)
    if callable(get_list):
        raw_values = [str(v) for v in get_list(header_name)]
        values = [v.strip() for v in raw_values] if strip_value else raw_values
        if not values:
            return (False, None, False)
        if len(values) > 1:
            return (True, None, True)
        return (True, values[0], False)

    target = header_name.lower()
    matched: list[str] = []
    for key, val in headers.items():
        if isinstance(key, str) and isinstance(val, str) and key.strip().lower() == target:
            matched.append(val.strip() if strip_value else val)
    if not matched:
        return (False, None, False)
    if len(matched) > 1:
        return (True, None, True)
    return (True, matched[0], False)


def _parse_strict_non_neg_int(raw: str) -> int | None:
    if not _NON_NEG_INT_RE.fullmatch(raw):
        return None
    return int(raw)


def _parse_positive_monotonic_ns(
    present: bool,
    raw: str | None,
    duplicated: bool,
) -> tuple[int | None, Literal["ok", "missing", "malformed"]]:
    if not present:
        return (None, "missing")
    if duplicated:
        return (None, "malformed")
    if raw is None or raw == "":
        return (None, "missing")
    if _NON_NEG_INT_RE.fullmatch(raw) is None:
        return (None, "malformed")
    value = int(raw)
    if value <= 0:
        return (None, "malformed")
    return (value, "ok")


def _parse_ttft_inference_style(
    response_headers: Mapping[str, str],
    *,
    expected_attempt_id: str,
    expected_clock: str,
    allowed_measurers: Collection[str] | None,
    required_measurer_prefix: str | None,
) -> TtftMeasurement:
    att_present, att_val, att_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_ATTEMPT_ID, strip_value=True
    )
    start_present, start_val, start_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_START_MONOTONIC_NS, strip_value=True
    )
    first_present, first_val, first_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS, strip_value=True
    )
    clock_present, clock_val, clock_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_CLOCK, strip_value=True
    )
    meas_present, meas_val, meas_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_MEASURER, strip_value=True
    )

    if not any((att_present, start_present, first_present, clock_present, meas_present)):
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            missing_reason="missing_headers",
        )

    start_ns, start_state = _parse_positive_monotonic_ns(start_present, start_val, start_dup)
    first_ns, first_state = _parse_positive_monotonic_ns(first_present, first_val, first_dup)
    clock = clock_val if (clock_present and not clock_dup and clock_val) else None
    measurer = meas_val if (meas_present and not meas_dup and meas_val) else None

    def _fail(
        reason: TtftMissingReason,
        *,
        out_start_ns: int | None = start_ns,
        out_first_ns: int | None = first_ns,
    ) -> TtftMeasurement:
        return TtftMeasurement(
            attempt_id=expected_attempt_id,
            start_monotonic_ns=out_start_ns,
            first_token_monotonic_ns=out_first_ns,
            ttft_ns=None,
            clock=clock,
            measurer=measurer,
            missing_reason=reason,
        )

    if not att_present or att_dup or not att_val:
        return _fail("attempt_id_mismatch" if att_dup else "missing_attempt_id")
    if att_val != expected_attempt_id:
        return _fail("attempt_id_mismatch")

    if not clock_present or clock_dup or not clock:
        return _fail("incompatible_clock" if clock_dup else "missing_clock")
    if clock != expected_clock:
        return _fail("incompatible_clock")

    if not meas_present or meas_dup or not measurer:
        return _fail("missing_measurer")
    if allowed_measurers is not None and measurer not in allowed_measurers:
        return _fail("unrecognized_measurer")
    if required_measurer_prefix is not None and not measurer.startswith(required_measurer_prefix):
        return _fail("unrecognized_measurer")

    if start_state == "missing":
        return _fail("missing_start_mark", out_start_ns=None)
    if start_state == "malformed":
        return _fail("malformed_start_mark", out_start_ns=None)
    if first_state == "missing":
        return _fail("missing_first_token_mark", out_first_ns=None)
    if first_state == "malformed":
        return _fail("malformed_first_token_mark", out_first_ns=None)

    assert start_ns is not None and first_ns is not None
    if first_ns < start_ns:
        return _fail("non_monotonic_order")

    return TtftMeasurement(
        attempt_id=expected_attempt_id,
        start_monotonic_ns=start_ns,
        first_token_monotonic_ns=first_ns,
        ttft_ns=first_ns - start_ns,
        clock=clock,
        measurer=measurer,
        missing_reason=None,
    )


def parse_ttft_response_headers(
    response_headers: Mapping[str, str],
    *,
    expected_attempt_id: str,
    expected_clock: str = TTFT_CANONICAL_CLOCK,
    allowed_measurers: Collection[str] | None = None,
    required_measurer_prefix: str | None = None,
    reason_style: TtftReasonStyle = "observability",
) -> TtftMeasurement:
    """Parse and fail-closed validate server-side TTFT headers for one physical attempt.

    Parameters
    ----------
    response_headers:
        HTTP response headers mapping (supports duplicate detection on ``httpx.Headers``
        via ``get_list`` as well as case-variant duplicates in plain dicts).
    expected_attempt_id:
        Expected ``X-Stackhand-Attempt-Id`` value sent on the physical request.
    expected_clock:
        Required ``X-Stackhand-Ttft-Clock`` value (defaults to ``TTFT_CANONICAL_CLOCK``).
    allowed_measurers:
        Optional explicit allowlist of accepted ``X-Stackhand-Ttft-Measurer`` values.
    required_measurer_prefix:
        Optional required prefix (e.g. ``EXPECTED_TTFT_MEASURER_PREFIX``) for the measurer header.
    reason_style:
        ``"observability"`` (default, OD-002 canonical codes, rejects leading/trailing whitespace
        in timestamp digits, allows ``0``) or ``"inference"`` (Group I codes, requires strictly
        positive marks ``> 0``, distinguishes ``missing_headers`` / ``malformed_start_mark`` /
        ``malformed_first_token_mark``, and echoes ``expected_attempt_id`` on failure).
    """
    if reason_style not in ("observability", "inference"):
        raise ValueError(f"Unsupported reason_style {reason_style!r}.")

    if reason_style == "inference":
        return _parse_ttft_inference_style(
            response_headers,
            expected_attempt_id=expected_attempt_id,
            expected_clock=expected_clock,
            allowed_measurers=allowed_measurers,
            required_measurer_prefix=required_measurer_prefix,
        )

    if not is_safe_technical_id(expected_attempt_id):
        raise ValueError("expected_attempt_id must be a safe non-empty technical identifier.")

    att_present, att_raw, att_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_ATTEMPT_ID, strip_value=True
    )
    clock_present, clock_raw, clock_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_CLOCK, strip_value=True
    )
    meas_present, meas_raw, meas_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_MEASURER, strip_value=True
    )
    start_present, raw_start, start_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_START_MONOTONIC_NS, strip_value=False
    )
    first_present, raw_first, first_dup = _lookup_header_ci(
        response_headers, TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS, strip_value=False
    )

    clean_attempt = att_raw if (att_present and not att_dup and att_raw) else None
    clean_clock = clock_raw if (clock_present and not clock_dup and clock_raw) else None
    clean_measurer = meas_raw if (meas_present and not meas_dup and meas_raw) else None

    def _fail(
        reason: TtftMissingReason,
        *,
        start_ns: int | None = None,
        first_ns: int | None = None,
    ) -> TtftMeasurement:
        return TtftMeasurement(
            attempt_id=clean_attempt,
            start_monotonic_ns=start_ns,
            first_token_monotonic_ns=first_ns,
            ttft_ns=None,
            clock=clean_clock,
            measurer=clean_measurer,
            missing_reason=reason,
        )

    # 1. Attempt correlation ID (duplicate headers rejected fail-closed)
    if att_dup:
        return _fail("attempt_id_mismatch")
    if clean_attempt is None:
        return _fail("attempt_id_missing")
    if clean_attempt != expected_attempt_id:
        return _fail("attempt_id_mismatch")

    # 2. Clock domain verification (duplicate headers rejected fail-closed)
    if clock_dup:
        return _fail("clock_incompatible")
    if clean_clock is None:
        return _fail("clock_missing")
    if clean_clock != expected_clock:
        return _fail("clock_incompatible")

    # 3. Measurer verification (duplicate headers rejected fail-closed)
    if meas_dup:
        return _fail("measurer_unrecognized")
    if clean_measurer is None:
        return _fail("measurer_missing")
    if allowed_measurers is not None and clean_measurer not in allowed_measurers:
        return _fail("measurer_unrecognized")
    if required_measurer_prefix is not None and not clean_measurer.startswith(required_measurer_prefix):
        return _fail("measurer_unrecognized")

    # 4. Presence of both monotonic marks (blank/whitespace-only treated as missing)
    start_has_text = start_dup or (start_present and raw_start is not None and bool(raw_start.strip()))
    first_has_text = first_dup or (first_present and raw_first is not None and bool(raw_first.strip()))
    if not start_has_text and not first_has_text:
        return _fail("both_marks_missing")
    if not start_has_text:
        return _fail("start_mark_missing")
    if not first_has_text:
        return _fail("first_token_mark_missing")

    # 5. Strict base-10 non-negative integer parsing (no whitespace, sign, float, hex, or duplicates)
    start_ns = (
        None
        if (start_dup or raw_start is None)
        else _parse_strict_non_neg_int(raw_start)
    )
    first_ns = (
        None
        if (first_dup or raw_first is None)
        else _parse_strict_non_neg_int(raw_first)
    )
    if start_ns is None or first_ns is None:
        return _fail("invalid_timestamp_format", start_ns=start_ns, first_ns=first_ns)

    # 6. Monotonic ordering invariant
    if first_ns < start_ns:
        return _fail("non_monotonic_order", start_ns=start_ns, first_ns=first_ns)

    return TtftMeasurement(
        attempt_id=clean_attempt,
        start_monotonic_ns=start_ns,
        first_token_monotonic_ns=first_ns,
        ttft_ns=first_ns - start_ns,
        clock=clean_clock,
        measurer=clean_measurer,
        missing_reason=None,
    )


__all__ = [
    "EXPECTED_TTFT_MEASURER_PREFIX",
    "TtftMeasurement",
    "TtftReasonStyle",
    "build_ttft_request_headers",
    "make_attempt_correlation_id",
    "parse_ttft_response_headers",
]

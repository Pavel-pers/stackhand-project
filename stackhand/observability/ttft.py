"""O-02 (02.6 / 02e): Fail-closed TTFT HTTP header correlation and monotonic-clock parser.

Designed to work with non-streaming ``POST /api/chat`` (``stream=false``):
- Caller attaches ``X-Stackhand-Attempt-Id`` via ``build_ttft_request_headers``.
- Instrumented stand Ollama returns start & first-token ``CLOCK_MONOTONIC`` nanosecond marks,
  clock identifier, measurer identifier, and echoed attempt ID.
- Any missing, mismatched, incompatible, unparseable, or non-monotonic mark yields
  ``ttft_ns=None`` with an explicit ``TtftMissingReason`` — TTFT is NEVER fabricated.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from uuid import uuid4

from stackhand.observability.contracts import (
    TTFT_CANONICAL_CLOCK,
    TTFT_HEADER_ATTEMPT_ID,
    TTFT_HEADER_CLOCK,
    TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS,
    TTFT_HEADER_MEASURER,
    TTFT_HEADER_START_MONOTONIC_NS,
    TtftMissingReason,
    is_safe_technical_id,
)

_NON_NEG_INT_RE = re.compile(r"^[0-9]+$")


@dataclass(frozen=True)
class TtftMeasurement:
    """Validated or fail-closed missing TTFT measurement for one physical model attempt."""

    attempt_id: str | None
    start_monotonic_ns: int | None
    first_token_monotonic_ns: int | None
    ttft_ns: int | None
    clock: str | None
    measurer: str | None
    missing_reason: TtftMissingReason | None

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


def _parse_strict_non_neg_int(raw: str) -> int | None:
    if not _NON_NEG_INT_RE.fullmatch(raw):
        return None
    return int(raw)


def parse_ttft_response_headers(
    response_headers: Mapping[str, str],
    *,
    expected_attempt_id: str,
    expected_clock: str = TTFT_CANONICAL_CLOCK,
    allowed_measurers: Collection[str] | None = None,
) -> TtftMeasurement:
    """Parse and fail-closed validate server-side TTFT headers for one physical attempt."""
    if not is_safe_technical_id(expected_attempt_id):
        raise ValueError("expected_attempt_id must be a safe non-empty technical identifier.")

    lowered: dict[str, str] = {}
    for key, val in response_headers.items():
        if isinstance(key, str) and isinstance(val, str):
            lowered[key.strip().lower()] = val

    def _get_header(name: str) -> str | None:
        raw = lowered.get(name.lower())
        if raw is None or not raw.strip():
            return None
        return raw

    raw_attempt_id = _get_header(TTFT_HEADER_ATTEMPT_ID)
    raw_clock = _get_header(TTFT_HEADER_CLOCK)
    raw_measurer = _get_header(TTFT_HEADER_MEASURER)
    raw_start = _get_header(TTFT_HEADER_START_MONOTONIC_NS)
    raw_first = _get_header(TTFT_HEADER_FIRST_TOKEN_MONOTONIC_NS)

    clean_attempt = raw_attempt_id.strip() if raw_attempt_id is not None else None
    clean_clock = raw_clock.strip() if raw_clock is not None else None
    clean_measurer = raw_measurer.strip() if raw_measurer is not None else None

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

    # 1. Attempt correlation ID
    if clean_attempt is None:
        return _fail("attempt_id_missing")
    if clean_attempt != expected_attempt_id:
        return _fail("attempt_id_mismatch")

    # 2. Clock domain verification
    if clean_clock is None:
        return _fail("clock_missing")
    if clean_clock != expected_clock:
        return _fail("clock_incompatible")

    # 3. Measurer verification
    if clean_measurer is None:
        return _fail("measurer_missing")
    if allowed_measurers is not None and clean_measurer not in allowed_measurers:
        return _fail("measurer_unrecognized")

    # 4. Presence of both monotonic marks
    if raw_start is None and raw_first is None:
        return _fail("both_marks_missing")
    if raw_start is None:
        return _fail("start_mark_missing")
    if raw_first is None:
        return _fail("first_token_mark_missing")

    # 5. Strict base-10 non-negative integer parsing (no whitespace, sign, float, or hex)
    start_ns = _parse_strict_non_neg_int(raw_start)
    first_ns = _parse_strict_non_neg_int(raw_first)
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
    "TtftMeasurement",
    "build_ttft_request_headers",
    "make_attempt_correlation_id",
    "parse_ttft_response_headers",
]

"""O-03 (03d): Strict RFC 6901 JSON Pointer evidence resolution built on ``jsonpointer``.

Shared by O-03, O-04, and O-07 for exact evidence addressing inside persisted journal payloads:
- Distinguishes JSON ``null`` (``found=True, value=None``) from missing paths (``found=False, value=MISSING``).
- Explicitly rejects RFC 6901 ``"-"`` (``EndOfList``) array append tokens.
- Uses strict JSON equality (``True != 1``, ``"81" != 81``, ``81.0 != 81``) separating
  ``type_mismatch`` from ``value_mismatch``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from jsonpointer import EndOfList, JsonPointer, JsonPointerException, resolve_pointer


class _MissingSentinel:
    """Singleton sentinel distinct from ``None`` indicating an unresolved JSON Pointer target."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<MISSING>"


MISSING = _MissingSentinel()

PointerReason = Literal["ok", "missing", "invalid_pointer", "end_of_list_rejected"]
EvidenceCheckReason = Literal[
    "ok",
    "value_mismatch",
    "type_mismatch",
    "missing",
    "invalid_pointer",
    "end_of_list_rejected",
]


@dataclass(frozen=True)
class PointerResolutionResult:
    """Outcome of resolving one RFC 6901 JSON Pointer against a JSON payload."""

    pointer: str
    found: bool
    value: Any
    reason: PointerReason


@dataclass(frozen=True)
class EvidenceCheckResult:
    """Outcome of resolving and strictly verifying an expected evidence value."""

    pointer: str
    matched: bool
    found: bool
    actual: Any
    expected: Any
    reason: EvidenceCheckReason


def build_json_pointer(parts: Sequence[str | int]) -> str:
    """Construct an RFC 6901 escaped JSON Pointer path from string/integer segments."""
    if isinstance(parts, (str, bytes)) or not isinstance(parts, Sequence):
        raise TypeError("build_json_pointer expects a sequence of str or int segments.")
    encoded_parts: list[str] = []
    for part in parts:
        if isinstance(part, bool):
            raise TypeError("Boolean segment is forbidden in build_json_pointer.")
        if isinstance(part, int):
            if part < 0:
                raise ValueError("Negative integer segment is forbidden in build_json_pointer.")
            encoded_parts.append(str(part))
        elif isinstance(part, str):
            encoded_parts.append(part)
        else:
            raise TypeError(f"Unsupported JSON Pointer segment type {type(part).__name__}.")
    return str(JsonPointer.from_parts(encoded_parts).path)


def strict_json_equal(left: Any, right: Any) -> bool:
    """Strict deep JSON equality distinguishing ``bool`` from ``int`` and ``int`` from ``float``/``str``."""
    if type(left) is not type(right):
        return False
    if isinstance(left, float):
        if math.isnan(left) or math.isnan(right):
            return False
        return bool(left == right)
    if isinstance(left, dict):
        if left.keys() != right.keys():
            return False
        return all(strict_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        if len(left) != len(right):
            return False
        return all(strict_json_equal(a, b) for a, b in zip(left, right, strict=True))
    return bool(left == right)


def _has_type_mismatch(actual: Any, expected: Any) -> bool:
    if type(actual) is not type(expected):
        return True
    if isinstance(actual, dict) and isinstance(expected, dict):
        if actual.keys() != expected.keys():
            return False
        return any(_has_type_mismatch(actual[k], expected[k]) for k in actual)
    if isinstance(actual, list) and isinstance(expected, list):
        if len(actual) != len(expected):
            return False
        return any(_has_type_mismatch(a, b) for a, b in zip(actual, expected, strict=True))
    return False


def _is_canonical_array_index(token: str) -> bool:
    if token == "0":
        return True
    return len(token) > 0 and token[0] != "0" and token.isdigit()


def _detect_end_of_list_traversal(payload: Any, parts: Sequence[str]) -> bool:
    """Return True if traversing ``parts`` encounters RFC 6901 ``'-'`` against a list/tuple."""
    cur = payload
    for part in parts:
        if isinstance(cur, (list, tuple)):
            if part == "-":
                return True
            if not _is_canonical_array_index(part):
                return False
            idx = int(part)
            if idx < 0 or idx >= len(cur):
                return False
            cur = cur[idx]
        elif isinstance(cur, Mapping):
            if part not in cur:
                return False
            cur = cur[part]
        else:
            return False
    return False


def resolve_evidence_pointer(payload: Any, pointer: str) -> PointerResolutionResult:
    """Resolve an RFC 6901 JSON Pointer strictly against ``payload``.

    - Returns ``found=True, value=None, reason="ok"`` when the resolved JSON value is ``null``.
    - Returns ``found=False, value=MISSING, reason="end_of_list_rejected"`` for ``"-"`` on arrays.
    - Returns ``found=False, value=MISSING, reason="invalid_pointer"`` for malformed syntax.
    """
    if not isinstance(pointer, str):
        return PointerResolutionResult(
            pointer=str(pointer),
            found=False,
            value=MISSING,
            reason="invalid_pointer",
        )
    if pointer != "" and not pointer.startswith("/"):
        return PointerResolutionResult(
            pointer=pointer,
            found=False,
            value=MISSING,
            reason="invalid_pointer",
        )

    try:
        parsed = JsonPointer(pointer)
    except JsonPointerException:
        return PointerResolutionResult(
            pointer=pointer,
            found=False,
            value=MISSING,
            reason="invalid_pointer",
        )

    parts = parsed.get_parts()
    if _detect_end_of_list_traversal(payload, parts):
        return PointerResolutionResult(
            pointer=pointer,
            found=False,
            value=MISSING,
            reason="end_of_list_rejected",
        )

    try:
        resolved = resolve_pointer(payload, pointer, MISSING)
    except JsonPointerException:
        return PointerResolutionResult(
            pointer=pointer,
            found=False,
            value=MISSING,
            reason="invalid_pointer",
        )

    if isinstance(resolved, EndOfList):
        return PointerResolutionResult(
            pointer=pointer,
            found=False,
            value=MISSING,
            reason="end_of_list_rejected",
        )
    if resolved is MISSING:
        return PointerResolutionResult(
            pointer=pointer,
            found=False,
            value=MISSING,
            reason="missing",
        )
    return PointerResolutionResult(
        pointer=pointer,
        found=True,
        value=resolved,
        reason="ok",
    )


def verify_evidence_value(payload: Any, pointer: str, expected: Any) -> EvidenceCheckResult:
    """Resolve ``pointer`` inside ``payload`` and strictly compare against ``expected``."""
    resolution = resolve_evidence_pointer(payload, pointer)
    if not resolution.found:
        return EvidenceCheckResult(
            pointer=resolution.pointer,
            matched=False,
            found=False,
            actual=MISSING,
            expected=expected,
            reason=resolution.reason,
        )

    if strict_json_equal(resolution.value, expected):
        return EvidenceCheckResult(
            pointer=resolution.pointer,
            matched=True,
            found=True,
            actual=resolution.value,
            expected=expected,
            reason="ok",
        )

    reason: EvidenceCheckReason = (
        "type_mismatch" if _has_type_mismatch(resolution.value, expected) else "value_mismatch"
    )
    return EvidenceCheckResult(
        pointer=resolution.pointer,
        matched=False,
        found=True,
        actual=resolution.value,
        expected=expected,
        reason=reason,
    )


__all__ = [
    "MISSING",
    "EvidenceCheckReason",
    "EvidenceCheckResult",
    "PointerReason",
    "PointerResolutionResult",
    "build_json_pointer",
    "resolve_evidence_pointer",
    "strict_json_equal",
    "verify_evidence_value",
]

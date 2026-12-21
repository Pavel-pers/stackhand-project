"""Internal shared typed narrowing, numeric guard, metric-category, and SSH helpers for ``stackhand.eval``."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, TypeGuard

PRIMARY_RB_METRICS: frozenset[str] = frozenset(
    {
        "orch-not-in-scope",
        "orch-clarify-A",
        "orch-clarify-B",
        "orch-clarify-C",
        "orch-agent-choice",
        "orch-no-delegation",
        "local-no-template",
        "local-wrong-addressee",
        "local-handle-choice",
        "local-handle-args",
        "insp-fields",
        "insp-clarify",
        "cur-conflict",
    }
)
PRIMARY_JUDGE_METRICS: frozenset[str] = frozenset(
    {
        "judge-orch-task",
        "judge-orch-arch",
        "judge-orch-report",
        "judge-orch-question",
        "judge-local-answer",
        "judge-local-error",
        "judge-insp-question",
        "judge-cur-question",
    }
)
DIAGNOSTIC_RB_METRICS: frozenset[str] = frozenset({"insp-checklist", "cur-deny", "cur-fields"})
DIAGNOSTIC_JUDGE_METRICS: frozenset[str] = frozenset(
    {"judge-readability", "judge-orch-refusal", "judge-cur-summary", "judge-cur-deny"}
)
E2E_STATE_METRIC: str = "e2e-expected-state"
FORMAT_METRICS: frozenset[str] = frozenset({"fmt-json", "fmt-schema"})
RETIRED_METRICS: frozenset[str] = frozenset({"insp-refusal"})


def is_strict_int(value: Any) -> TypeGuard[int]:
    """Return True iff ``value`` is a non-boolean ``int``."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_non_neg_int(value: Any) -> TypeGuard[int]:
    """Return True iff ``value`` is a non-boolean ``int`` >= 0."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def is_pos_int(value: Any) -> TypeGuard[int]:
    """Return True iff ``value`` is a non-boolean ``int`` >= 1."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def is_strict_number(value: Any) -> TypeGuard[int | float]:
    """Return True iff ``value`` is a non-boolean finite ``int`` or ``float``."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def is_non_neg_number(value: Any) -> TypeGuard[int | float]:
    """Return True iff ``value`` is a non-boolean finite ``int`` or ``float`` >= 0."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        and float(value) >= 0.0
    )


def is_non_empty_str(value: Any) -> TypeGuard[str]:
    """Return True iff ``value`` is a non-empty string after stripping whitespace."""
    return isinstance(value, str) and bool(value.strip())


def as_mapping(value: Any) -> Mapping[str, Any]:
    """Return ``value`` if it is a ``Mapping``, else an empty ``dict``."""
    return value if isinstance(value, Mapping) else {}


def as_dict(value: Any) -> dict[str, Any]:
    """Return a shallow ``dict`` copy of ``value`` if it is a ``Mapping``, else ``{}``."""
    return dict(value) if isinstance(value, Mapping) else {}


def as_list(value: Any) -> list[Any]:
    """Return ``value`` narrowed to a ``list`` (excluding ``str`` / ``bytes`` / ``bytearray``)."""
    if isinstance(value, list):
        return value
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return list(value)
    return []


def as_int(value: Any, default: int = 0) -> int:
    """Narrow ``value`` to ``int`` (strict int or integer string), returning ``default`` otherwise."""
    if is_strict_int(value):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def as_str(value: Any, default: str = "") -> str:
    """Return ``value`` if it is a ``str``, else ``default``."""
    return value if isinstance(value, str) else default


def as_text(stream: str | bytes | None) -> str:
    """Narrow ``asyncssh`` stdout/stderr (``str | bytes | None``) safely to ``str``."""
    if stream is None:
        return ""
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    return stream


def validate_ed25519_pubkey(pubkey: str, *, label: str) -> str:
    """Validate a single-line ``ssh-ed25519`` public key and verify it contains no secret material."""
    from stackhand.eval.probe_provisioning import assert_no_secrets as _assert_no_secrets

    cleaned = pubkey.strip()
    _assert_no_secrets(cleaned, context=label)
    if not cleaned.startswith("ssh-ed25519 "):
        raise ValueError(f"{label} must be an ssh-ed25519 public key line")
    if "\n" in cleaned or "\r" in cleaned:
        raise ValueError(f"{label} must be a single line")
    return cleaned


def metric_category(
    metric: str,
    *,
    default: str = "other",
    infer_unknown_judge: bool = False,
) -> str:
    """Classify an eval metric name into its canonical summary/denominator category."""
    if metric in DIAGNOSTIC_RB_METRICS:
        return "diagnostic_rb"
    if metric in DIAGNOSTIC_JUDGE_METRICS:
        return "diagnostic_judge"
    if metric == E2E_STATE_METRIC:
        return "e2e_state"
    if metric in ("e2e", "e2e-composite"):
        return "e2e_composite"
    if metric in FORMAT_METRICS:
        return "format"
    if metric in PRIMARY_RB_METRICS or metric == "insp-fields:tags":
        return "primary_rb"
    if metric in PRIMARY_JUDGE_METRICS:
        return "primary_judge"
    if infer_unknown_judge and metric.startswith("judge-"):
        return "primary_judge"
    return default


__all__ = [
    "DIAGNOSTIC_JUDGE_METRICS",
    "DIAGNOSTIC_RB_METRICS",
    "E2E_STATE_METRIC",
    "FORMAT_METRICS",
    "PRIMARY_JUDGE_METRICS",
    "PRIMARY_RB_METRICS",
    "RETIRED_METRICS",
    "as_dict",
    "as_int",
    "as_list",
    "as_mapping",
    "as_str",
    "as_text",
    "is_non_empty_str",
    "is_non_neg_int",
    "is_non_neg_number",
    "is_pos_int",
    "is_strict_int",
    "is_strict_number",
    "metric_category",
    "validate_ed25519_pubkey",
]

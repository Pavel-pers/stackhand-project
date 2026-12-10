"""Canonical JSON serialization, HTML-tag escaping, timestamp validation, and word counting."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any


def dumps_model_json(value: Any) -> str:
    """Serialize data for model messages according to context-assembly.md and validation-feedback.md.

    Uses compact sorted JSON with ensure_ascii=False and allow_nan=False, then escapes
    `<`, `>`, and `&` as `\\u003c`, `\\u003e`, and `\\u0026` so embedded text cannot forge
    template control tags while decoding back losslessly via json.loads.
    """
    raw = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def format_iso_timestamp(value: datetime | str) -> str:
    """Validate and return a timezone-aware ISO 8601 timestamp string.

    Preserves an already-valid timezone-aware ISO 8601 string verbatim so repeated
    context assembly stays byte-for-byte deterministic.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("ISO 8601 timestamp must include timezone offset")
        return value.isoformat()
    if not isinstance(value, str) or not value.strip():
        raise ValueError("ISO 8601 timestamp must be a non-empty string or aware datetime")
    if value != value.strip():
        raise ValueError("ISO 8601 timestamp must not contain leading or trailing whitespace")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"Invalid ISO 8601 timestamp: {value!r}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"ISO 8601 timestamp must include timezone offset: {value!r}")
    return value


def count_words(text: str) -> int:
    """Count words as non-empty whitespace-delimited tokens per server-record.md."""
    return len(text.split())


__all__ = [
    "count_words",
    "dumps_model_json",
    "format_iso_timestamp",
]

"""Shared artifact safety, Markdown section upsert & Ollama ``/api/ps`` helpers (Phase I-7)."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

from stackhand.observability.redaction import SecretLeakageError, assert_no_secrets

_IPV4_RE = re.compile(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b")
_PERSONAL_PATH_RE = re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\{1,2}Users\\{1,2}|[A-Za-z]:/Users/)")
_PEM_KEY_MARKERS: tuple[str, ...] = (
    "BEGIN OPENSSH PRIVATE KEY",
    "BEGIN PRIVATE KEY",
    "BEGIN RSA PRIVATE KEY",
    "BEGIN EC PRIVATE KEY",
)
_HTML_COMMENT_MARKER_RE = re.compile(r"^\s*<!--\s*(.+?)\s*-->\s*$")
_SECTION_MARKER_LINE_RE = re.compile(r"(?m)^[ \t]*<!--\s*/?[A-Z][A-Z0-9_/-]*\s*-->[ \t]*$")


def find_first_section_marker_offset(text: str, *, start: int = 0) -> int | None:
    """Return the character offset of the first standalone HTML section-marker line at or after ``start``."""
    match = _SECTION_MARKER_LINE_RE.search(text, pos=start)
    return match.start() if match is not None else None


def _derive_end_marker(marker: str) -> str:
    """Derive canonical closing marker for a start marker (e.g. ``<!-- X -->`` → ``<!-- X_END -->``)."""
    match = _HTML_COMMENT_MARKER_RE.match(marker)
    if match is not None:
        inner = match.group(1).strip()
        if inner.endswith("_START"):
            return f"<!-- {inner[:-6]}_END -->"
        return f"<!-- {inner}_END -->"
    return f"{marker}_END"


def _join_markdown_blocks(parts: Sequence[str]) -> str:
    non_empty = [part.strip() for part in parts if part and part.strip()]
    if not non_empty:
        return ""
    return "\n\n".join(non_empty) + "\n"


def upsert_markdown_section(
    existing_text: str,
    marker: str,
    section_body: str,
    *,
    end_marker: str | None = None,
    prepend_if_missing: bool = False,
) -> str:
    """Idempotently insert or replace ONLY one marker-delimited Markdown section.

    Supports both paired markers (``<!-- X_START --> ... <!-- X_END -->`` or
    ``<!-- X --> ... <!-- X_END -->``) and legacy single-marker blocks (e.g.
    ``<!-- I11_LIVE_PATHS_SECTION -->`` followed by ``<!-- I12_ADR008_SECTION -->``),
    cleanly upgrading legacy blocks to paired delimiters without touching sibling sections.
    """
    clean_marker = marker.strip()
    if not clean_marker:
        raise ValueError("marker must be a non-empty string")
    resolved_end = (
        end_marker.strip() if end_marker is not None else _derive_end_marker(clean_marker)
    )
    if not resolved_end or resolved_end == clean_marker:
        raise ValueError("end_marker must be non-empty and distinct from marker")

    body = section_body.strip()
    if body.startswith(clean_marker):
        body = body[len(clean_marker) :].lstrip("\r\n")
    if body.endswith(resolved_end):
        body = body[: -len(resolved_end)].rstrip("\r\n")
    wrapped = (
        f"{clean_marker}\n\n{body}\n\n{resolved_end}"
        if body
        else f"{clean_marker}\n{resolved_end}"
    )

    if not existing_text or not existing_text.strip():
        return f"{wrapped}\n"

    start_idx = existing_text.find(clean_marker)
    if start_idx != -1:
        after_start = start_idx + len(clean_marker)
        end_idx = existing_text.find(resolved_end, after_start)
        if end_idx != -1:
            prefix = existing_text[:start_idx]
            suffix = existing_text[end_idx + len(resolved_end) :]
            return _join_markdown_blocks((prefix, wrapped, suffix))

        # Legacy single-marker block: terminate immediately before the next section marker (if any).
        next_offset = find_first_section_marker_offset(existing_text, start=after_start)
        prefix = existing_text[:start_idx]
        suffix = existing_text[next_offset:] if next_offset is not None else ""
        return _join_markdown_blocks((prefix, wrapped, suffix))

    if prepend_if_missing:
        return _join_markdown_blocks((wrapped, existing_text))
    return _join_markdown_blocks((existing_text, wrapped))


def _find_disallowed_public_ipv4s(text: str) -> list[str]:
    """Return sorted unique external global IPv4 literals found in ``text``."""
    hits: set[str] = set()
    for match in _IPV4_RE.finditer(text):
        candidate = match.group(1)
        try:
            addr = ipaddress.IPv4Address(candidate)
        except ValueError:
            continue
        if addr.is_global:
            hits.add(candidate)
    return sorted(hits)


def assert_artifact_clean(
    payload_or_text: Any,
    *,
    forbidden_public_ips: Sequence[str] = (),
    check_personal_paths: bool = True,
    check_public_ips: bool = True,
    context: str = "artifact",
) -> None:
    """Enforce zero secrets, zero PEM keys, zero raw public IPs & zero personal local paths."""
    if isinstance(payload_or_text, str):
        assert_no_secrets({context: payload_or_text}, path=f"$.{context}")
        serialized = payload_or_text
    else:
        assert_no_secrets(payload_or_text, path=f"$.{context}")
        serialized = json.dumps(payload_or_text, ensure_ascii=False)

    for marker in _PEM_KEY_MARKERS:
        if marker in serialized:
            raise ValueError(f"{context} contains forbidden private-key marker {marker!r}.")

    for ip in forbidden_public_ips:
        if ip and ip in serialized:
            raise ValueError(
                f"{context} contains forbidden raw external public IP {ip!r}; "
                "use logical host names or stand overlay IPs (10.0.1.x)."
            )

    if check_public_ips:
        global_ips = _find_disallowed_public_ipv4s(serialized)
        if global_ips:
            raise ValueError(
                f"{context} contains raw external public IPv4 literal(s): {global_ips!r}."
            )

    if check_personal_paths:
        m_path = _PERSONAL_PATH_RE.search(serialized)
        if m_path is not None:
            raise ValueError(
                f"{context} contains personal filesystem path prefix {m_path.group(0)!r}; "
                "use clean repo-relative references only."
            )


def _strict_non_neg_int(value: Any) -> int | None:
    """Return ``value`` iff it is an exact non-negative ``int`` (explicitly rejecting ``bool``)."""
    return value if type(value) is int and value >= 0 else None


def parse_ollama_ps_entry(
    entry: Mapping[str, Any],
    *,
    expected_tag: str | None = None,
) -> dict[str, Any]:
    """Parse one Ollama ``/api/ps`` ``models[]`` entry with strict int validation (no ``bool``)."""
    raw_name = entry.get("name")
    raw_model = entry.get("model")
    name = raw_name if isinstance(raw_name, str) else None
    model = raw_model if isinstance(raw_model, str) else None

    size_int = _strict_non_neg_int(entry.get("size"))
    vram_int = _strict_non_neg_int(entry.get("size_vram"))
    ctx_int = _strict_non_neg_int(entry.get("context_length"))

    cpu_offload = (
        max(0, size_int - vram_int)
        if size_int is not None and vram_int is not None
        else None
    )
    full_vram_fit = (
        vram_int >= size_int > 0
        if size_int is not None and vram_int is not None
        else None
    )
    size_gib = round(float(size_int) / (1024**3), 2) if size_int is not None else None
    size_vram_gib = round(float(vram_int) / (1024**3), 2) if vram_int is not None else None

    result: dict[str, Any] = {
        "name": name if name is not None else model,
        "digest": entry.get("digest"),
        "size_bytes": size_int,
        "size_vram_bytes": vram_int,
        "size_gib": size_gib,
        "size_vram_gib": size_vram_gib,
        "cpu_offload_bytes": cpu_offload,
        "full_vram_fit": full_vram_fit,
        "context_length": ctx_int,
        "expires_at": entry.get("expires_at"),
        "details": entry.get("details"),
    }
    if expected_tag is not None:
        result["matches_tag"] = (name == expected_tag) or (model == expected_tag)
    return result


__all__ = [
    "SecretLeakageError",
    "assert_artifact_clean",
    "find_first_section_marker_offset",
    "parse_ollama_ps_entry",
    "upsert_markdown_section",
]

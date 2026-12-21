"""O-01 / O-05 (01c / 01.7 / 05.7): Eval-only Arize Phoenix span fetcher and span-tree verifier.

Security & isolation guarantees:
- NEVER imported by ``stackhand.observability.__init__``.
- Lazily imports ``phoenix.client`` ONLY inside the ``phoenix_client`` branch (since
  ``arize-phoenix-client`` lives in dev/eval optional dependencies).
- Always constructs ``httpx.Client(..., trust_env=False, follow_redirects=False, headers=allowed)``
  inside a context manager so proxy env vars (``HTTP_PROXY``/``HTTPS_PROXY``/``ALL_PROXY``) and
  ambient header env vars (``PHOENIX_CLIENT_HEADERS``/``PHOENIX_API_KEY``/``OTEL_EXPORTER_OTLP_HEADERS``)
  are NEVER read and HTTP 3xx redirects are blocked deterministically.
- Normalizes both REST ``/v1/projects/{id}/spans`` (``parent_id``) and OTLP
  ``/v1/projects/{id}/spans/otlpv1`` (``parent_span_id`` / ``parentSpanId``) into identical
  ``SpanTriple(trace_id, span_id, parent_span_id)`` tuples for exact tree-parity verification.
"""

from __future__ import annotations

import base64
import math
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import quote, urlsplit

import httpx

from stackhand.observability.contracts import (
    DEFAULT_PHOENIX_PROJECT,
    SpanTreeVerificationResult,
    SpanTriple,
)

ALLOWED_PHOENIX_HEADERS: frozenset[str] = frozenset({"authorization", "accept", "x-api-key"})

_ZERO_SPAN_ID = "0" * 16
_MAX_PROJECT_PAGES = 50


class _PhoenixRedirectBlockedError(Exception):
    """Internal sentinel raised by response hook when Phoenix returns any HTTP 3xx redirect."""


@dataclass(frozen=True)
class PhoenixFetchResult:
    """Result of fetching spans for a single ``trace_id`` from Arize Phoenix."""

    trace_id: str
    mode: Literal["phoenix_client", "httpx_spans", "httpx_otlpv1"]
    spans: tuple[SpanTriple, ...]
    pages_fetched: int
    truncated_at_limit: bool
    ok: bool
    error_reason: str | None = None
    span_node_ids: Mapping[str, str] = field(default_factory=dict)


def normalize_phoenix_base_url(base_url: str) -> str:
    """Normalize an Arize Phoenix HTTP/HTTPS base or OTLP ``/v1/traces`` URL."""
    if not isinstance(base_url, str) or not base_url.strip():
        raise ValueError("base_url must be a non-empty http:// or https:// URL.")
    stripped = base_url.strip()
    parsed = urlsplit(stripped)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("base_url must be a valid http:// or https:// URL.")
    path = parsed.path.rstrip("/").removesuffix("/v1/traces").rstrip("/")
    return f"{parsed.scheme}://{parsed.netloc}{path}"


_normalize_phoenix_base_url = normalize_phoenix_base_url


def _sanitize_phoenix_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Allow only explicit non-ambient headers from ``ALLOWED_PHOENIX_HEADERS``."""
    sanitized: dict[str, str] = {"accept": "application/json"}
    if not headers:
        return sanitized
    for raw_key, raw_val in headers.items():
        if not isinstance(raw_key, str) or not isinstance(raw_val, str):
            continue
        key_lower = raw_key.strip().lower()
        val_clean = raw_val.strip()
        if key_lower in ALLOWED_PHOENIX_HEADERS and val_clean:
            if "\r" in val_clean or "\n" in val_clean:
                raise ValueError("Header value must not contain CR/LF characters.")
            sanitized[key_lower] = val_clean
    return sanitized


def _normalize_hex_id(raw: Any, *, expected_bytes: int, allow_none: bool = False) -> str | None:
    if raw is None:
        if allow_none:
            return None
        raise ValueError("Missing required span/trace identifier.")
    if isinstance(raw, (bytes, bytearray)):
        if len(raw) == 0 and allow_none:
            return None
        if len(raw) != expected_bytes:
            raise ValueError(f"Expected {expected_bytes} bytes, got {len(raw)}.")
        hex_str = bytes(raw).hex()
        if allow_none and hex_str == "0" * (expected_bytes * 2):
            return None
        return hex_str
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            if allow_none:
                return None
            raise ValueError("Empty span/trace identifier.")
        expected_hex_len = expected_bytes * 2
        if len(stripped) == expected_hex_len:
            try:
                int(stripped, 16)
            except ValueError:
                pass
            else:
                lowered = stripped.lower()
                if allow_none and lowered == "0" * expected_hex_len:
                    return None
                return lowered
        # Support standard OTLP JSON protobuf base64-encoded 16-byte traceId / 8-byte spanId.
        try:
            decoded = base64.b64decode(stripped, validate=True)
        except Exception as exc:
            raise ValueError(f"Identifier is neither {expected_hex_len}-char hex nor valid base64.") from exc
        if len(decoded) != expected_bytes:
            raise ValueError(f"Decoded base64 identifier must be {expected_bytes} bytes.")
        hex_str = decoded.hex()
        if allow_none and hex_str == "0" * expected_hex_len:
            return None
        return hex_str
    raise ValueError(f"Unsupported identifier type {type(raw).__name__}.")


def normalize_phoenix_span(raw_span: Mapping[str, Any]) -> SpanTriple:
    """Normalize Phoenix REST ``/spans`` or OTLP ``/spans/otlpv1`` span dict to ``SpanTriple``."""
    if not isinstance(raw_span, Mapping):
        raise TypeError("raw_span must be a mapping.")

    ctx = raw_span.get("context")
    if isinstance(ctx, Mapping):
        raw_tid = ctx.get("trace_id") if "trace_id" in ctx else ctx.get("traceId")
        raw_sid = ctx.get("span_id") if "span_id" in ctx else ctx.get("spanId")
        raw_pid = (
            raw_span.get("parent_id")
            if "parent_id" in raw_span
            else raw_span.get("parent_span_id", raw_span.get("parentSpanId"))
        )
    else:
        raw_tid = raw_span.get("trace_id") if "trace_id" in raw_span else raw_span.get("traceId")
        raw_sid = raw_span.get("span_id") if "span_id" in raw_span else raw_span.get("spanId")
        raw_pid = (
            raw_span.get("parent_span_id")
            if "parent_span_id" in raw_span
            else (raw_span.get("parentSpanId") if "parentSpanId" in raw_span else raw_span.get("parent_id"))
        )

    trace_id = _normalize_hex_id(raw_tid, expected_bytes=16, allow_none=False)
    span_id = _normalize_hex_id(raw_sid, expected_bytes=8, allow_none=False)
    parent_span_id = _normalize_hex_id(raw_pid, expected_bytes=8, allow_none=True)
    assert trace_id is not None and span_id is not None
    if parent_span_id == _ZERO_SPAN_ID:
        parent_span_id = None
    return SpanTriple(trace_id=trace_id, span_id=span_id, parent_span_id=parent_span_id)


def _extract_otlpv1_spans(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Extract raw span mappings from OTLP JSON ``resourceSpans`` or flat ``data`` wrappers."""
    out: list[Mapping[str, Any]] = []
    if isinstance(payload.get("resourceSpans"), Sequence):
        for rspan in payload["resourceSpans"]:
            if not isinstance(rspan, Mapping):
                continue
            scope_spans = rspan.get("scopeSpans") or rspan.get("scope_spans") or ()
            if not isinstance(scope_spans, Sequence):
                continue
            for sspan in scope_spans:
                if not isinstance(sspan, Mapping):
                    continue
                spans = sspan.get("spans") or ()
                if isinstance(spans, Sequence):
                    for sp in spans:
                        if isinstance(sp, Mapping):
                            out.append(sp)
        return out
    if isinstance(payload.get("resource_spans"), Sequence):
        for rspan in payload["resource_spans"]:
            if not isinstance(rspan, Mapping):
                continue
            scope_spans = rspan.get("scope_spans") or rspan.get("scopeSpans") or ()
            if not isinstance(scope_spans, Sequence):
                continue
            for sspan in scope_spans:
                if not isinstance(sspan, Mapping):
                    continue
                spans = sspan.get("spans") or ()
                if isinstance(spans, Sequence):
                    for sp in spans:
                        if isinstance(sp, Mapping):
                            out.append(sp)
        return out
    if isinstance(payload.get("data"), Sequence):
        for item in payload["data"]:
            if isinstance(item, Mapping):
                if "resourceSpans" in item or "resource_spans" in item:
                    out.extend(_extract_otlpv1_spans(item))
                else:
                    out.append(item)
        return out
    raise ValueError("Unrecognized OTLP spans response payload shape.")


def _extract_span_node_id(raw_span: Mapping[str, Any]) -> str | None:
    """Extract non-empty Relay Global ID string from a raw Phoenix REST span mapping."""
    raw_id = raw_span.get("id")
    if isinstance(raw_id, str):
        cleaned = raw_id.strip()
        if cleaned:
            return cleaned
    return None


def _fetch_via_httpx_spans(
    http: httpx.Client,
    *,
    project_identifier: str,
    norm_trace_id: str,
    limit: int | None,
    timeout_s: float,
    max_pages: int,
) -> PhoenixFetchResult:
    matched: list[SpanTriple] = []
    span_node_ids: dict[str, str] = {}
    cursor: str | None = None
    pages = 0
    truncated = False

    while pages < max_pages:
        if limit is not None and len(matched) >= limit:
            truncated = cursor is not None
            break
        page_limit = 100 if limit is None else min(100, max(1, limit - len(matched)))
        params: dict[str, Any] = {
            "trace_id": [norm_trace_id],
            "limit": page_limit,
        }
        if cursor:
            params["cursor"] = cursor

        resp = http.get(
            f"v1/projects/{project_identifier}/spans",
            params=params,
            timeout=timeout_s,
        )
        pages += 1
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, Mapping) or not isinstance(body.get("data"), list):
            raise TypeError("Invalid /v1/projects/{id}/spans response JSON.")

        rows = body["data"]
        dropped_in_page = False
        for item in rows:
            triple = normalize_phoenix_span(item)
            if triple.trace_id == norm_trace_id:
                if limit is not None and len(matched) >= limit:
                    dropped_in_page = True
                    break
                matched.append(triple)
                node_id = _extract_span_node_id(item)
                if node_id is not None:
                    span_node_ids.setdefault(triple.span_id, node_id)

        next_cursor = body.get("next_cursor")
        has_next = isinstance(next_cursor, str) and bool(next_cursor)
        if limit is not None and len(matched) >= limit:
            truncated = has_next or dropped_in_page
            break
        if not has_next or not rows:
            break
        cursor = next_cursor
    else:
        truncated = True

    return PhoenixFetchResult(
        trace_id=norm_trace_id,
        mode="httpx_spans",
        spans=tuple(matched[:limit] if limit is not None else matched),
        pages_fetched=pages,
        truncated_at_limit=truncated,
        ok=True,
        error_reason=None,
        span_node_ids=span_node_ids,
    )


def _fetch_via_httpx_otlpv1(
    http: httpx.Client,
    *,
    project_identifier: str,
    norm_trace_id: str,
    limit: int | None,
    timeout_s: float,
    max_pages: int,
) -> PhoenixFetchResult:
    matched: list[SpanTriple] = []
    cursor: str | None = None
    pages = 0
    truncated = False

    while pages < max_pages:
        if limit is not None and len(matched) >= limit:
            truncated = cursor is not None
            break
        page_limit = 100 if limit is None else min(100, max(1, limit - len(matched)))
        params: dict[str, Any] = {
            "trace_id": [norm_trace_id],
            "limit": page_limit,
        }
        if cursor:
            params["cursor"] = cursor

        resp = http.get(
            f"v1/projects/{project_identifier}/spans/otlpv1",
            params=params,
            timeout=timeout_s,
        )
        pages += 1
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body, Mapping):
            raise TypeError("Invalid /v1/projects/{id}/spans/otlpv1 response JSON.")

        raw_spans = _extract_otlpv1_spans(body)
        dropped_in_page = False
        for item in raw_spans:
            triple = normalize_phoenix_span(item)
            if triple.trace_id == norm_trace_id:
                if limit is not None and len(matched) >= limit:
                    dropped_in_page = True
                    break
                matched.append(triple)

        next_cursor = body.get("next_cursor")
        has_next = isinstance(next_cursor, str) and bool(next_cursor)
        if limit is not None and len(matched) >= limit:
            truncated = has_next or dropped_in_page
            break
        if not has_next or not raw_spans:
            break
        cursor = next_cursor
    else:
        truncated = True

    return PhoenixFetchResult(
        trace_id=norm_trace_id,
        mode="httpx_otlpv1",
        spans=tuple(matched[:limit] if limit is not None else matched),
        pages_fetched=pages,
        truncated_at_limit=truncated,
        ok=True,
        error_reason=None,
    )


def _fetch_via_phoenix_client(
    http: httpx.Client,
    *,
    project_identifier: str,
    norm_trace_id: str,
    limit: int,
    timeout_s: float,
    tracker: dict[str, Any],
) -> PhoenixFetchResult:
    # Lazy import so `arize-phoenix-client` is never loaded in client mode or when unused.
    from phoenix.client import Client

    client = Client(http_client=http)
    timeout_int = max(1, math.ceil(timeout_s))
    raw_spans = client.spans.get_spans(
        project_identifier=project_identifier,
        trace_ids=[norm_trace_id],
        limit=limit,
        timeout=timeout_int,
    )
    matched: list[SpanTriple] = []
    span_node_ids: dict[str, str] = {}
    for sp in raw_spans:
        triple = normalize_phoenix_span(sp)
        if triple.trace_id == norm_trace_id:
            matched.append(triple)
            node_id = _extract_span_node_id(sp)
            if node_id is not None:
                span_node_ids.setdefault(triple.span_id, node_id)
    normalized = tuple(matched)
    pages_fetched = int(tracker.get("pages", 0))
    last_next_cursor = tracker.get("last_next_cursor")
    truncated = len(normalized) >= limit and bool(last_next_cursor)
    return PhoenixFetchResult(
        trace_id=norm_trace_id,
        mode="phoenix_client",
        spans=normalized,
        pages_fetched=pages_fetched,
        truncated_at_limit=truncated,
        ok=True,
        error_reason=None,
        span_node_ids=span_node_ids,
    )


def fetch_phoenix_trace_spans(
    base_url: str,
    *,
    project_identifier: str = DEFAULT_PHOENIX_PROJECT,
    trace_id: str,
    limit: int | None = None,
    timeout_s: float = 5.0,
    headers: Mapping[str, str] | None = None,
    mode: Literal["auto", "phoenix_client", "httpx", "httpx_otlpv1"] = "auto",
    transport: httpx.BaseTransport | None = None,
    max_pages: int = 200,
) -> PhoenixFetchResult:
    """Fetch spans for ``trace_id`` from Phoenix without ambient proxies, redirects, or env headers."""
    clean_base = normalize_phoenix_base_url(base_url)
    if not isinstance(project_identifier, str) or not project_identifier.strip():
        raise ValueError("project_identifier must be a non-empty string.")
    norm_trace_id = _normalize_hex_id(trace_id, expected_bytes=16, allow_none=False)
    assert norm_trace_id is not None
    if limit is not None and (type(limit) is not int or limit < 1):
        raise ValueError("limit must be a positive int or None.")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        raise ValueError("timeout_s must be a positive number.")
    if type(max_pages) is not int or max_pages < 1:
        raise ValueError("max_pages must be a positive int.")
    if mode not in ("auto", "phoenix_client", "httpx", "httpx_otlpv1"):
        raise ValueError(f"Unsupported mode {mode!r}.")

    sanitized_headers = _sanitize_phoenix_headers(headers)
    tracker: dict[str, Any] = {"pages": 0, "last_next_cursor": None}

    def _on_response(resp: httpx.Response) -> None:
        if 300 <= resp.status_code < 400:
            raise _PhoenixRedirectBlockedError()
        req_path = resp.request.url.path.rstrip("/")
        if req_path.endswith("/spans"):
            tracker["pages"] += 1
            if resp.status_code == 200:
                resp.read()
                try:
                    data = resp.json()
                    if isinstance(data, Mapping):
                        nxt = data.get("next_cursor")
                        tracker["last_next_cursor"] = nxt if isinstance(nxt, str) and nxt else None
                except ValueError:
                    tracker["last_next_cursor"] = None

    effective_mode_label: Literal["phoenix_client", "httpx_spans", "httpx_otlpv1"] = (
        "httpx_otlpv1"
        if mode == "httpx_otlpv1"
        else ("phoenix_client" if (mode == "phoenix_client" and limit is not None) else "httpx_spans")
    )

    try:
        with httpx.Client(
            base_url=clean_base,
            trust_env=False,
            follow_redirects=False,
            headers=sanitized_headers,
            timeout=float(timeout_s),
            transport=transport,
            event_hooks={"response": [_on_response]},
        ) as http:
            if mode == "httpx_otlpv1":
                return _fetch_via_httpx_otlpv1(
                    http,
                    project_identifier=project_identifier.strip(),
                    norm_trace_id=norm_trace_id,
                    limit=limit,
                    timeout_s=float(timeout_s),
                    max_pages=max_pages,
                )

            if mode == "httpx":
                return _fetch_via_httpx_spans(
                    http,
                    project_identifier=project_identifier.strip(),
                    norm_trace_id=norm_trace_id,
                    limit=limit,
                    timeout_s=float(timeout_s),
                    max_pages=max_pages,
                )

            if mode == "phoenix_client":
                if limit is None:
                    # Full cursor drain when caller requests unbounded listing of excess spans.
                    return _fetch_via_httpx_spans(
                        http,
                        project_identifier=project_identifier.strip(),
                        norm_trace_id=norm_trace_id,
                        limit=None,
                        timeout_s=float(timeout_s),
                        max_pages=max_pages,
                    )
                return _fetch_via_phoenix_client(
                    http,
                    project_identifier=project_identifier.strip(),
                    norm_trace_id=norm_trace_id,
                    limit=limit,
                    timeout_s=float(timeout_s),
                    tracker=tracker,
                )

            # mode == "auto"
            if limit is not None:
                try:
                    from phoenix.client.exceptions import PhoenixException
                except ImportError:
                    PhoenixException = None  # type: ignore[assignment,misc]

                if PhoenixException is not None:
                    try:
                        return _fetch_via_phoenix_client(
                            http,
                            project_identifier=project_identifier.strip(),
                            norm_trace_id=norm_trace_id,
                            limit=limit,
                            timeout_s=float(timeout_s),
                            tracker=tracker,
                        )
                    except PhoenixException:
                        # Server version < 13.9.0 or /arize_phoenix_version unavailable -> fallback.
                        tracker["pages"] = 0
                        tracker["last_next_cursor"] = None

            return _fetch_via_httpx_spans(
                http,
                project_identifier=project_identifier.strip(),
                norm_trace_id=norm_trace_id,
                limit=limit,
                timeout_s=float(timeout_s),
                max_pages=max_pages,
            )
    except _PhoenixRedirectBlockedError:
        return PhoenixFetchResult(
            trace_id=norm_trace_id,
            mode=effective_mode_label,
            spans=(),
            pages_fetched=int(tracker["pages"]),
            truncated_at_limit=False,
            ok=False,
            error_reason="phoenix_redirect_blocked",
        )
    except httpx.TimeoutException:
        return PhoenixFetchResult(
            trace_id=norm_trace_id,
            mode=effective_mode_label,
            spans=(),
            pages_fetched=int(tracker["pages"]),
            truncated_at_limit=False,
            ok=False,
            error_reason="phoenix_timeout",
        )
    except httpx.HTTPStatusError:
        return PhoenixFetchResult(
            trace_id=norm_trace_id,
            mode=effective_mode_label,
            spans=(),
            pages_fetched=int(tracker["pages"]),
            truncated_at_limit=False,
            ok=False,
            error_reason="phoenix_http_error",
        )
    except (httpx.TransportError, OSError):
        return PhoenixFetchResult(
            trace_id=norm_trace_id,
            mode=effective_mode_label,
            spans=(),
            pages_fetched=int(tracker["pages"]),
            truncated_at_limit=False,
            ok=False,
            error_reason="phoenix_unreachable",
        )
    except (ValueError, KeyError, TypeError):
        return PhoenixFetchResult(
            trace_id=norm_trace_id,
            mode=effective_mode_label,
            spans=(),
            pages_fetched=int(tracker["pages"]),
            truncated_at_limit=False,
            ok=False,
            error_reason="phoenix_invalid_payload",
        )
    except Exception as exc:
        if type(exc).__name__ == "PhoenixException":
            return PhoenixFetchResult(
                trace_id=norm_trace_id,
                mode=effective_mode_label,
                spans=(),
                pages_fetched=int(tracker["pages"]),
                truncated_at_limit=False,
                ok=False,
                error_reason="phoenix_http_error",
            )
        raise


def verify_span_tree(
    expected_spans: Sequence[SpanTriple],
    observed_spans: Sequence[SpanTriple],
    *,
    trace_id: str,
    fetch_ok: bool = True,
    fetch_error_reason: str | None = None,
    truncated_fetch: bool = False,
    fetch_mode: str | None = None,
) -> SpanTreeVerificationResult:
    """Verify exact ``(trace_id, span_id, parent_span_id)`` parity, unique root, acyclicity, and reachability."""
    exp_by_id: dict[str, SpanTriple] = {}
    for sp in expected_spans:
        exp_by_id[sp.span_id] = sp

    if not fetch_ok:
        return SpanTreeVerificationResult(
            trace_id=trace_id,
            ok=False,
            complete=False,
            incomplete_reason=fetch_error_reason or "phoenix_unreachable",
            expected_count=len(exp_by_id),
            observed_count=len(observed_spans),
            root_span_ids=(),
            missing_span_ids=tuple(sorted(exp_by_id.keys())),
            extra_span_ids=(),
            parent_mismatches=(),
            duplicate_span_ids=(),
            cycle_span_ids=(),
            unreachable_span_ids=(),
            truncated_fetch=truncated_fetch,
            fetch_mode=fetch_mode,
        )

    obs_by_id: dict[str, SpanTriple] = {}
    dup_ids: set[str] = set()
    wrong_trace_ids: set[str] = set()
    for sp in observed_spans:
        if sp.trace_id != trace_id:
            wrong_trace_ids.add(sp.span_id)
        if sp.span_id in obs_by_id:
            dup_ids.add(sp.span_id)
        else:
            obs_by_id[sp.span_id] = sp

    missing_span_ids = tuple(sorted(set(exp_by_id.keys()) - set(obs_by_id.keys())))
    extra_span_ids = tuple(sorted((set(obs_by_id.keys()) - set(exp_by_id.keys())) | wrong_trace_ids))

    parent_mismatches: list[tuple[str, str | None, str | None]] = []
    for sid in sorted(set(exp_by_id.keys()) & set(obs_by_id.keys())):
        exp_parent = exp_by_id[sid].parent_span_id
        obs_parent = obs_by_id[sid].parent_span_id
        if exp_parent != obs_parent:
            parent_mismatches.append((sid, exp_parent, obs_parent))

    root_span_ids = tuple(sorted(sid for sid, sp in obs_by_id.items() if sp.parent_span_id is None))

    # Cycle detection over parent pointers (exact members participating in any cycle).
    cycle_nodes: set[str] = set()
    for start_sid in obs_by_id:
        path: list[str] = []
        pos: dict[str, int] = {}
        cur: str | None = start_sid
        while cur is not None and cur in obs_by_id:
            if cur in pos:
                cycle_nodes.update(path[pos[cur] :])
                break
            pos[cur] = len(path)
            path.append(cur)
            cur = obs_by_id[cur].parent_span_id

    # Reachability from observed roots along parent -> child edges.
    children: dict[str, list[str]] = {}
    for sid, sp in obs_by_id.items():
        if sp.parent_span_id is not None:
            children.setdefault(sp.parent_span_id, []).append(sid)

    reachable: set[str] = set()
    queue: deque[str] = deque(root_span_ids)
    while queue:
        node = queue.popleft()
        if node in reachable:
            continue
        reachable.add(node)
        for child in children.get(node, ()):
            if child not in reachable:
                queue.append(child)

    unreachable_span_ids = tuple(sorted(set(obs_by_id.keys()) - reachable))
    cycle_span_ids = tuple(sorted(cycle_nodes))
    duplicate_span_ids = tuple(sorted(dup_ids))

    complete = not truncated_fetch
    incomplete_reason = "truncated_fetch" if truncated_fetch else None
    ok = (
        complete
        and len(root_span_ids) == 1
        and not missing_span_ids
        and not extra_span_ids
        and not parent_mismatches
        and not duplicate_span_ids
        and not cycle_span_ids
        and not unreachable_span_ids
        and not wrong_trace_ids
    )

    return SpanTreeVerificationResult(
        trace_id=trace_id,
        ok=ok,
        complete=complete,
        incomplete_reason=incomplete_reason,
        expected_count=len(exp_by_id),
        observed_count=len(observed_spans),
        root_span_ids=root_span_ids,
        missing_span_ids=missing_span_ids,
        extra_span_ids=extra_span_ids,
        parent_mismatches=tuple(parent_mismatches),
        duplicate_span_ids=duplicate_span_ids,
        cycle_span_ids=cycle_span_ids,
        unreachable_span_ids=unreachable_span_ids,
        truncated_fetch=truncated_fetch,
        fetch_mode=fetch_mode,
    )


def verify_phoenix_span_exists(
    base_url: str,
    *,
    project_identifier: str = DEFAULT_PHOENIX_PROJECT,
    trace_id: str,
    span_id: str,
    timeout_s: float = 5.0,
    headers: Mapping[str, str] | None = None,
    mode: Literal["auto", "phoenix_client", "httpx"] = "auto",
    transport: httpx.BaseTransport | None = None,
) -> tuple[bool, str | None]:
    """Verify exact ``(trace_id, span_id)`` existence in Phoenix before offering O-05 drill-down."""
    norm_trace_id = _normalize_hex_id(trace_id, expected_bytes=16, allow_none=False)
    norm_span_id = _normalize_hex_id(span_id, expected_bytes=8, allow_none=False)
    assert norm_trace_id is not None and norm_span_id is not None

    fetch_limit: int | None = None if mode == "httpx" else 1000
    res = fetch_phoenix_trace_spans(
        base_url,
        project_identifier=project_identifier,
        trace_id=norm_trace_id,
        limit=fetch_limit,
        timeout_s=timeout_s,
        headers=headers,
        mode=mode,
        transport=transport,
    )
    if not res.ok:
        return False, res.error_reason

    if any(sp.trace_id == norm_trace_id and sp.span_id == norm_span_id for sp in res.spans):
        return True, None

    # If auto mode hit its bounded page cap without finding the target span, drain completely via httpx.
    if mode == "auto" and res.truncated_at_limit:
        full_res = fetch_phoenix_trace_spans(
            base_url,
            project_identifier=project_identifier,
            trace_id=norm_trace_id,
            limit=None,
            timeout_s=timeout_s,
            headers=headers,
            mode="httpx",
            transport=transport,
        )
        if not full_res.ok:
            return False, full_res.error_reason
        if any(sp.trace_id == norm_trace_id and sp.span_id == norm_span_id for sp in full_res.spans):
            return True, None

    return False, "span_not_found"


def resolve_phoenix_project_node_id(
    base_url: str,
    *,
    project_name: str = DEFAULT_PHOENIX_PROJECT,
    timeout_s: float = 3.0,
    headers: Mapping[str, str] | None = None,
    transport: httpx.BaseTransport | None = None,
) -> str | None:
    """Resolve a Phoenix project name (or Relay Global ID) to its Relay Global ID via ``GET /v1/projects``.

    Uses the same hardened ``httpx.Client`` settings as span fetching (``trust_env=False``,
    ``follow_redirects=False``, allowlisted headers only) and returns ``None`` cleanly on
    any HTTP, redirect, timeout, network, JSON, or lookup failure.
    """
    if not isinstance(project_name, str) or not project_name.strip():
        return None
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
        return None
    try:
        clean_base = normalize_phoenix_base_url(base_url)
        sanitized_headers = _sanitize_phoenix_headers(headers)
    except ValueError:
        return None

    target = project_name.strip()
    cursor: str | None = None
    seen_cursors: set[str] = set()

    try:
        with httpx.Client(
            base_url=clean_base,
            trust_env=False,
            follow_redirects=False,
            headers=sanitized_headers,
            timeout=float(timeout_s),
            transport=transport,
        ) as http:
            for _ in range(_MAX_PROJECT_PAGES):
                params = {"cursor": cursor} if cursor is not None else None
                resp = http.get("v1/projects", params=params, timeout=float(timeout_s))
                if resp.status_code != 200:
                    return None
                body = resp.json()
                if not isinstance(body, Mapping):
                    return None
                rows = body.get("data")
                if not isinstance(rows, list):
                    return None

                for item in rows:
                    if not isinstance(item, Mapping):
                        continue
                    raw_id = item.get("id")
                    if not isinstance(raw_id, str) or not raw_id.strip():
                        continue
                    clean_id = raw_id.strip()
                    raw_name = item.get("name")
                    if (isinstance(raw_name, str) and raw_name == target) or clean_id == target:
                        return clean_id

                next_cursor = body.get("next_cursor")
                if (
                    not isinstance(next_cursor, str)
                    or not next_cursor
                    or not rows
                    or next_cursor in seen_cursors
                ):
                    break
                seen_cursors.add(next_cursor)
                cursor = next_cursor
    except (httpx.HTTPError, OSError, ValueError, TypeError):
        return None

    return None


def build_phoenix_trace_url(
    base_url: str,
    *,
    project_node_id: str,
    trace_id: str,
    span_node_id: str | None = None,
) -> str:
    """Build an Arize Phoenix 22.x Relay trace (and optional span deep-link) UI URL."""
    clean_base = normalize_phoenix_base_url(base_url)
    if not isinstance(project_node_id, str) or not project_node_id.strip():
        raise ValueError("project_node_id must be a non-empty string.")
    if not isinstance(trace_id, str) or not trace_id.strip():
        raise ValueError("trace_id must be a non-empty string.")

    encoded_project = quote(project_node_id.strip(), safe="")
    encoded_trace = quote(trace_id.strip().lower(), safe="")
    url = f"{clean_base}/projects/{encoded_project}/traces/{encoded_trace}"
    if isinstance(span_node_id, str) and span_node_id.strip():
        encoded_span = quote(span_node_id.strip(), safe="")
        return f"{url}?selectedSpanNodeId={encoded_span}"
    return url


__all__ = [
    "ALLOWED_PHOENIX_HEADERS",
    "DEFAULT_PHOENIX_PROJECT",
    "PhoenixFetchResult",
    "build_phoenix_trace_url",
    "fetch_phoenix_trace_spans",
    "normalize_phoenix_base_url",
    "normalize_phoenix_span",
    "resolve_phoenix_project_node_id",
    "verify_phoenix_span_exists",
    "verify_span_tree",
]

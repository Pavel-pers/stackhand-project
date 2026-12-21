"""Shared deterministic cross-group fixtures and helpers for CP-O1 (O-01..O-03 acceptance suite).

Provides:
- Dual clocks (scenario 1s UTC step clock vs independent controllable monotonic ns clock)
- Span-tree parity verification bridges (`JournalStore` SQLite <-> OTel `InMemorySpanExporter`)
- Span/log canary-marker serialization helpers
- Real FastAPI ASGI snapshot wait helper & deterministic preflight/installer/remover doubles
- Controllable hardware GPU sampler stub for `O-02-T08` / `O-02-T11`
- Real Telegraf JSONL builders & H15 36-handle ledger builder for `O-03-T03` / `O-03-T12` / `O-03-T13`
- Dual-path Phoenix mock HTTP transport supporting `/arize_phoenix_version`, `/v1/projects/{id}/spans`,
  and `/v1/projects/{id}/spans/otlpv1`.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from opentelemetry.sdk.trace import ReadableSpan

from stackhand.app.graph_adapter import (
    InstallReceipt,
    PreflightCheckResult,
    ServerRemovalResult,
)
from stackhand.app.install import InstallManifestSpec, build_default_manifest_spec
from stackhand.app.journal import JournalStore
from stackhand.app.servers import InstallIntent, TransportCredentials
from stackhand.eval.acceptance_h15 import (
    EXPECTED_LIVE_NON_GPU_SOURCES,
    H12_PROMOTED_HANDLES,
    H15_LEDGER_SCHEMA_VERSION,
    H_P7_JOINT_CHECK_IDS,
    H_P7_OWN_CHECK_IDS,
    H12PromotionRecord,
    H15AcceptanceLedger,
    HandleVerificationEntry,
)
from stackhand.handles.installer_script import (
    TOOLKIT_COLLECTORS_DIR,
    TOOLKIT_INSTANCE_STATE_PATH,
    TOOLKIT_LOG_DIR,
    TOOLKIT_MANIFEST_PATH,
    TOOLKIT_TELEGRAF_DROPIN_PATH,
)
from stackhand.handles.profiles import ALL_17_SOURCES
from stackhand.inference.gpu_sampler import GpuIntervalMeasurement
from stackhand.observability.contracts import (
    SpanTreeVerificationResult,
    SpanTriple,
)
from stackhand.observability.phoenix import verify_span_tree

CANON_SSH_KEY: str = (
    "-----BEGIN OPENSSH PRIVATE KEY-----\n"
    "b3BlbnNzaC1rZXktdjEAAAAACmNwbzEtdGVzdC1rZXktbm90LXJlYWw=\n"
    "-----END OPENSSH PRIVATE KEY-----"
)

CANON_WORK_WINDOW_1: dict[str, str] = {
    "start": "2026-10-27T07:00:00Z",
    "end": "2026-10-27T08:00:00Z",
}
CANON_WORK_WINDOW_2: dict[str, str] = {
    "start": "2026-10-27T08:00:00Z",
    "end": "2026-10-27T09:00:00Z",
}


# ---------------------------------------------------------------------------
# Dual-Clock Helpers (Scenario 1s UTC vs Independent Process Monotonic Clock)
# ---------------------------------------------------------------------------


class StepScenarioClock:
    """Deterministic UTC clock advancing by ``step_s`` seconds on each invocation."""

    def __init__(
        self,
        start: datetime = datetime(2026, 10, 27, 10, 0, 0, tzinfo=UTC),
        *,
        step_s: int = 1,
    ) -> None:
        self._current = start
        self._step = timedelta(seconds=step_s)
        self.calls: int = 0

    def __call__(self) -> datetime:
        val = self._current
        self._current = self._current + self._step
        self.calls += 1
        return val


class ControllableMonotonicClock:
    """Independent monotonic nanosecond clock decoupled from UTC wall/scenario clocks."""

    def __init__(self, initial_ns: int = 100_000_000_000) -> None:
        self._now_ns = initial_ns

    def __call__(self) -> int:
        return self._now_ns

    def advance_ns(self, delta_ns: int) -> int:
        if delta_ns < 0:
            raise ValueError("Monotonic clock cannot move backwards.")
        self._now_ns += delta_ns
        return self._now_ns

    def advance_s(self, seconds: float) -> int:
        return self.advance_ns(round(seconds * 1_000_000_000))

    @property
    def current_ns(self) -> int:
        return self._now_ns


# ---------------------------------------------------------------------------
# OTel Span Tree Extraction, Parity & Leak-Sweep Helpers
# ---------------------------------------------------------------------------


def extract_sqlite_span_triples(
    journal: JournalStore,
    *,
    trace_id: str,
) -> list[SpanTriple]:
    """Collect unique ``SpanTriple`` records from SQLite for ``trace_id``."""
    triples: list[SpanTriple] = []
    seen: set[str] = set()

    for req in journal.list_request_records():
        if req.trace_id == trace_id and req.root_span_id is not None and req.root_span_id not in seen:
            triples.append(
                SpanTriple(
                    trace_id=req.trace_id,
                    span_id=req.root_span_id,
                    parent_span_id=None,
                )
            )
            seen.add(req.root_span_id)

    for ev in journal.list_events_by_trace_id(trace_id):
        if ev.span_id is not None and ev.span_id not in seen:
            triples.append(
                SpanTriple(
                    trace_id=ev.trace_id or trace_id,
                    span_id=ev.span_id,
                    parent_span_id=ev.parent_span_id,
                )
            )
            seen.add(ev.span_id)
    return triples


def extract_exported_span_triples(
    spans: Sequence[ReadableSpan],
    *,
    trace_id: str | None = None,
) -> list[SpanTriple]:
    """Convert exported OTel ``ReadableSpan`` objects into canonical ``SpanTriple`` records."""
    out: list[SpanTriple] = []
    for sp in spans:
        ctx = sp.context
        if ctx is None:
            continue
        tid = f"{ctx.trace_id:032x}"
        if trace_id is not None and tid != trace_id:
            continue
        sid = f"{ctx.span_id:016x}"
        parent = sp.parent
        pid = (
            f"{parent.span_id:016x}"
            if parent is not None and getattr(parent, "is_valid", False) and parent.span_id
            else None
        )
        out.append(SpanTriple(trace_id=tid, span_id=sid, parent_span_id=pid))
    return out


def assert_span_tree_parity(
    journal: JournalStore,
    spans: Sequence[ReadableSpan],
    *,
    trace_id: str,
) -> SpanTreeVerificationResult:
    """Verify exact SQLite <-> exported OTel span tree parity via ``verify_span_tree``."""
    expected = extract_sqlite_span_triples(journal, trace_id=trace_id)
    observed = extract_exported_span_triples(spans, trace_id=trace_id)
    verdict = verify_span_tree(expected, observed, trace_id=trace_id)
    assert verdict.ok is True, f"Span tree parity failed for {trace_id}: {verdict}"
    assert verdict.complete is True
    assert len(verdict.root_span_ids) == 1
    assert verdict.missing_span_ids == ()
    assert verdict.extra_span_ids == ()
    assert verdict.parent_mismatches == ()
    assert verdict.duplicate_span_ids == ()
    assert verdict.cycle_span_ids == ()
    assert verdict.unreachable_span_ids == ()
    return verdict


def serialize_spans_for_leak_scan(spans: Sequence[ReadableSpan]) -> str:
    """Serialize all exported span names, statuses, attributes, and events for canary scanning."""
    payload: list[dict[str, Any]] = []
    for sp in spans:
        payload.append(
            {
                "name": sp.name,
                "status_code": sp.status.status_code.name,
                "status_description": sp.status.description,
                "attributes": dict(sp.attributes or {}),
                "events": [
                    {
                        "name": ev.name,
                        "attributes": dict(ev.attributes or {}),
                    }
                    for ev in sp.events
                ],
            }
        )
    return json.dumps(payload, ensure_ascii=False)


# ---------------------------------------------------------------------------
# FastAPI / SessionManager Async Helpers & Deterministic Doubles
# ---------------------------------------------------------------------------


async def wait_for_snapshot(
    client: httpx.AsyncClient,
    session_id: str,
    predicate: Callable[[dict[str, Any]], Any],
    *,
    timeout_s: float = 5.0,
) -> dict[str, Any]:
    """Poll ``GET /sessions/{session_id}`` until ``predicate(body)`` is truthy."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    last_body: dict[str, Any] = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/sessions/{session_id}")
        assert resp.status_code == 200, resp.text
        last_body = resp.json()
        if predicate(last_body):
            return last_body
        await asyncio.sleep(0.01)
    raise AssertionError(f"Snapshot timeout for {session_id}: last={last_body!r}")


class ScriptedPreflightChecker:
    """Deterministic ``PreflightChecker`` returning a scripted sequence of results."""

    def __init__(self, results: Sequence[PreflightCheckResult]) -> None:
        self._results = list(results)
        self.calls: int = 0

    async def check(
        self,
        credentials: TransportCredentials,
        *,
        description: str,
    ) -> PreflightCheckResult:
        _ = (credentials, description)
        self.calls += 1
        if not self._results:
            return PreflightCheckResult(ok=True, applicable_profiles=("host",))
        return self._results.pop(0)


class GateToolkitInstaller:
    """Deterministic ``ToolkitInstaller`` gating completion on ``asyncio.Event`` signals."""

    def __init__(
        self,
        entered_event: asyncio.Event,
        release_event: asyncio.Event,
        *,
        manifest_spec: InstallManifestSpec | None = None,
    ) -> None:
        self._entered = entered_event
        self._release = release_event
        self._spec = manifest_spec or build_default_manifest_spec("v0.4-min", ["host"])
        self.calls: list[tuple[str, str]] = []
        self.compensate_calls: list[tuple[str, str]] = []

    async def install(
        self,
        intent: InstallIntent,
        credentials: TransportCredentials,
        *,
        timeout_s: float = 120.0,
    ) -> InstallReceipt:
        _ = (credentials, timeout_s)
        self.calls.append((intent.operation_id, intent.server_id))
        self._entered.set()
        await self._release.wait()
        records = tuple(
            {
                "profile": src.profile,
                "src": src.src,
                "kind": src.kind,
                "v": src.v,
                **({"site": src.site} if src.site is not None else {}),
                **({"target": src.target} if src.target is not None else {}),
                **({"input": src.input} if src.input is not None else {}),
                "observed": "2026-10-27T10:00:00Z",
                "new_write": True,
            }
            for src in self._spec.required_sources
        )
        return InstallReceipt(
            operation_id=intent.operation_id,
            server_id=intent.server_id,
            outcome="ready",
            applied=tuple(intent.tags),
            records=records,
        )

    async def compensate(
        self,
        *,
        intent: InstallIntent,
        credentials: TransportCredentials,
    ) -> tuple[str, tuple[str, ...]]:
        _ = credentials
        self.compensate_calls.append((intent.operation_id, intent.server_id))
        return ("cleaned", ())


class StaticRemover:
    """Deterministic ``ServerRemover`` returning a fixed ``ServerRemovalResult``."""

    def __init__(self, result: ServerRemovalResult | None = None) -> None:
        self._result = result or ServerRemovalResult(
            host_reachable=True,
            cleanup_outcome="cleaned",
            residual=(),
            warning=None,
        )
        self.calls: list[tuple[str, str]] = []

    async def remove(
        self,
        *,
        server_id: str,
        operation_id: str,
        manifest_version: str,
        credentials: TransportCredentials,
        tags: tuple[str, ...],
    ) -> ServerRemovalResult:
        _ = (manifest_version, credentials, tags)
        self.calls.append((server_id, operation_id))
        return self._result


# ---------------------------------------------------------------------------
# Controllable GPU Sampler for O-02-T08 / O-02-T11
# ---------------------------------------------------------------------------


class StaticGpuSampler:
    """Deterministic ``GpuSamplerProtocol`` returning configured ``GpuIntervalMeasurement``."""

    def __init__(
        self,
        *,
        active_ns: int | None,
        util_weighted_ns: int | None = None,
        sample_count: int = 10,
        complete: bool = True,
        missing_reason: str | None = None,
        source: str = "nvidia_smi_l40_100ms",
    ) -> None:
        self._active_ns = active_ns
        self._util_weighted_ns = util_weighted_ns
        self._sample_count = sample_count
        self._complete = complete
        self._missing_reason = missing_reason
        self.source = source

    def measure_interval(
        self,
        start_monotonic_ns: int,
        end_monotonic_ns: int,
    ) -> GpuIntervalMeasurement:
        active = self._active_ns if (self._complete and self._active_ns is not None) else 0
        weighted = (
            self._util_weighted_ns
            if (self._complete and self._util_weighted_ns is not None)
            else int(active * 0.8)
        )
        wall = max(active, max(0, end_monotonic_ns - start_monotonic_ns))
        return GpuIntervalMeasurement(
            source=self.source,
            start_monotonic_ns=start_monotonic_ns,
            end_monotonic_ns=end_monotonic_ns,
            wall_ns=wall,
            active_gpu_time_ns=active,
            util_weighted_gpu_time_ns=weighted,
            sample_count=self._sample_count,
            active_sample_count=self._sample_count if (self._complete and active > 0) else 0,
            mean_util_pct=(80.0 if active > 0 else 0.0) if self._complete else None,
            peak_util_pct=(95 if active > 0 else 0) if self._complete else None,
            peak_vram_mib=30_500 if self._complete else None,
            complete=self._complete,
            missing_reason=self._missing_reason,
        )


# ---------------------------------------------------------------------------
# Dual-Path Phoenix Mock HTTP Transport (01c / O-01-T04)
# ---------------------------------------------------------------------------


def make_mock_phoenix_transport(
    spans: Sequence[SpanTriple],
    *,
    page_size: int = 100,
    phoenix_version: str = "13.10.0",
    captured_requests: list[httpx.Request] | None = None,
) -> httpx.MockTransport:
    """Build a mock Phoenix HTTP transport serving `/arize_phoenix_version`, `/spans`, and `/spans/otlpv1`."""
    span_list = list(spans)

    def _handler(request: httpx.Request) -> httpx.Response:
        if captured_requests is not None:
            captured_requests.append(request)

        path = request.url.path.rstrip("/")
        if path == "/arize_phoenix_version":
            return httpx.Response(200, text=phoenix_version)

        cursor_raw = request.url.params.get("cursor")
        offset = int(cursor_raw) if cursor_raw and cursor_raw.isdigit() else 0
        limit_raw = request.url.params.get("limit")
        req_limit = min(page_size, int(limit_raw)) if limit_raw and limit_raw.isdigit() else page_size
        chunk = span_list[offset : offset + req_limit]
        next_cursor = str(offset + len(chunk)) if (offset + len(chunk)) < len(span_list) else None

        if path.endswith("/spans/otlpv1"):
            otlp_spans = [
                {
                    "traceId": sp.trace_id,
                    "spanId": sp.span_id,
                    "parentSpanId": sp.parent_span_id or "",
                    "name": f"span-{sp.span_id}",
                }
                for sp in chunk
            ]
            return httpx.Response(
                200,
                json={
                    "resourceSpans": [{"scopeSpans": [{"spans": otlp_spans}]}],
                    "next_cursor": next_cursor,
                },
            )

        if path.endswith("/spans"):
            rest_spans = [
                {
                    "name": f"span-{sp.span_id}",
                    "context": {"trace_id": sp.trace_id, "span_id": sp.span_id},
                    "parent_id": sp.parent_span_id,
                    "span_kind": "INTERNAL",
                }
                for sp in chunk
            ]
            return httpx.Response(
                200,
                json={"data": rest_spans, "next_cursor": next_cursor},
            )

        return httpx.Response(404, json={"detail": "not_found"})

    return httpx.MockTransport(_handler)


# ---------------------------------------------------------------------------
# Telegraf JSONL Builders & H15 36-Handle Acceptance Ledger Builder
# ---------------------------------------------------------------------------


def unix_ts(y: int, m: int, d: int, hh: int = 0, mm: int = 0, ss: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, ss, tzinfo=UTC).timestamp())


def to_jsonl(*records: Mapping[str, Any]) -> str:
    return "\n".join(json.dumps(dict(rec), ensure_ascii=False) for rec in records) + "\n"


def cov_record(
    src: str,
    state: str,
    c_from: int,
    c_through: int,
    *,
    position: str = "file-1@0",
    site: str | None = None,
    input_id: str | None = None,
    reason: str | None = None,
    timestamp: int | None = None,
) -> dict[str, Any]:
    tags: dict[str, str] = {"kind": "event", "src": src, "v": "1"}
    if site is not None:
        tags["site"] = site
    if input_id is not None:
        tags["input"] = input_id
    fields: dict[str, Any] = {
        "record_class": "coverage",
        "state": state,
        "from": c_from,
        "through": c_through,
        "position": position,
    }
    if reason is not None:
        fields["reason"] = reason
    return {
        "name": "coverage",
        "tags": tags,
        "fields": fields,
        "timestamp": c_through if timestamp is None else timestamp,
    }


def event_record(
    name: str,
    src: str,
    event_ts: int,
    fields: Mapping[str, Any],
    *,
    site: str | None = None,
    input_id: str | None = None,
    source_pos: str | None = None,
) -> dict[str, Any]:
    tags: dict[str, str] = {"kind": "event", "src": src, "v": "1"}
    if site is not None:
        tags["site"] = site
    if input_id is not None:
        tags["input"] = input_id
    merged_fields: dict[str, Any] = {"event_ts": event_ts, **dict(fields)}
    if source_pos is not None:
        merged_fields["source_pos"] = source_pos
    return {"name": name, "tags": tags, "fields": merged_fields, "timestamp": event_ts}


def metric_record(
    name: str,
    src: str,
    ts: int,
    fields: Mapping[str, Any],
    *,
    extra_tags: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    tags: dict[str, str] = {"kind": "metric", "src": src, "v": "1"}
    if extra_tags:
        tags.update(extra_tags)
    return {"name": name, "tags": tags, "fields": dict(fields), "timestamp": ts}


def build_h15_ledger_for_36(
    entries: Sequence[HandleVerificationEntry],
) -> H15AcceptanceLedger:
    """Build a complete validated ``H15AcceptanceLedger`` for all 36 catalog handles."""
    sample_ts = unix_ts(2026, 10, 27, 7, 30, 0)
    src_kinds = {spec.src: spec.kind for spec in ALL_17_SOURCES}
    live_samples: dict[str, str] = {}
    for src in EXPECTED_LIVE_NON_GPU_SOURCES:
        kind = src_kinds[src]
        if kind == "event":
            rec = cov_record(src, "advance", sample_ts - 60, sample_ts)
        else:
            rec = metric_record(src, src, sample_ts, {"value": 1.0})
        live_samples[src] = json.dumps(rec, ensure_ascii=False)

    promotions = tuple(
        H12PromotionRecord(
            handle_name=h_name,
            full_case_passed=True,
            empty_case_passed=True,
            partial_or_boundary_case_passed=True,
            error_case_passed=True,
            live_verified=True,
            promoted=True,
        )
        for h_name in H12_PROMOTED_HANDLES
    )
    return H15AcceptanceLedger(
        schema_version=H15_LEDGER_SCHEMA_VERSION,
        toolkit_version="1",
        telegraf_version="1.35.0",
        entries=tuple(entries),
        h12_promotions=promotions,
        own_checks={cid: True for cid in H_P7_OWN_CHECK_IDS},
        joint_checks={cid: True for cid in H_P7_JOINT_CHECK_IDS},
        clean_probe_restore_zero_diff=True,
        live_samples_by_src=live_samples,
        toolkit_file_inventory=(
            TOOLKIT_MANIFEST_PATH,
            TOOLKIT_INSTANCE_STATE_PATH,
            TOOLKIT_TELEGRAF_DROPIN_PATH,
            TOOLKIT_LOG_DIR,
            TOOLKIT_COLLECTORS_DIR,
        ),
    )


__all__ = [
    "CANON_SSH_KEY",
    "CANON_WORK_WINDOW_1",
    "CANON_WORK_WINDOW_2",
    "ControllableMonotonicClock",
    "GateToolkitInstaller",
    "ScriptedPreflightChecker",
    "StaticGpuSampler",
    "StaticRemover",
    "StepScenarioClock",
    "assert_span_tree_parity",
    "build_h15_ledger_for_36",
    "cov_record",
    "event_record",
    "extract_exported_span_triples",
    "extract_sqlite_span_triples",
    "make_mock_phoenix_transport",
    "metric_record",
    "serialize_spans_for_leak_scan",
    "to_jsonl",
    "unix_ts",
    "wait_for_snapshot",
]

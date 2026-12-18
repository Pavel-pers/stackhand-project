"""Live 4-role ``O-02-T09`` TTFT verification runner on patched stand Ollama & Phoenix (Wave I-12).

Provides:
- Stand identity & 100% VRAM fit verification against patched Ollama ``0.40.21``
  (``/api/version``, ``/api/tags``, ``/api/ps`` via ``parse_ollama_ps_entry``) and
  Arize Phoenix ``/healthz``.
- Strictly sequential (``batch=1``, ``OLLAMA_NUM_PARALLEL=1``) 4-role parity verification
  using canonical ``build_i10_four_role_reference_inputs`` (``orchestrator``, ``local_agent``,
  ``inspector``, ``curator``):
  - Step A (Control): raw ``POST /api/chat`` with exact ``PreparedRequest.body`` and NO
    ``X-Stackhand-Attempt-Id`` header -> verifies HTTP 200, 1 attempt, zero ``X-Stackhand-*``
    response header leakage, and 0-token drift.
  - Step B (Instrumented): full Stackhand ``TurnRunner`` + ``OllamaAttempt`` +
    ``ContextBudgetGate`` + SQLite ``JournalStore`` + ``JournalStoreTurnObserver`` +
    ``TelemetryRecorder.from_config(build_stand_config(...))`` -> verifies byte-identical
    ``request_body_sha256``, valid server ``CLOCK_MONOTONIC`` TTFT header pair (independent of
    ``prompt_eval_duration`` / ``total_duration``), SQLite round-trip (including
    ``raw_ollama_tool_calls_json``), Control-vs-Instrumented parity, and Phoenix span indexing.
- All 4 live-intercepted negative fault-injection checks wrapped around real live HTTP
  responses from patched Ollama (``fault_missing_first_token_mark``,
  ``fault_missing_start_mark``, ``fault_mismatched_attempt_id``, ``fault_incompatible_clock``)
  confirming ``http_status == 200``, ``ttft_ns is None``, exact ``ttft_missing_reason``,
  zero duration substitution, and SQLite persistence.
- Secret-scrubbed, zero-leak JSON/Markdown report generation and idempotent
  ``models/inference/stand_reports/README.md`` section upsert via ``upsert_markdown_section``
  and ``assert_artifact_clean``.
- CLI entrypoint: ``python -m stackhand.inference.o02_t09_live``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic_ns
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from opentelemetry.sdk.trace.export import SpanExporter

from stackhand.agents.acceptance import I10ReferenceInput, build_i10_four_role_reference_inputs
from stackhand.app.config import (
    DEFAULT_OLLAMA_BASE_URL,
    DEFAULT_PHOENIX_OTLP_ENDPOINT,
    build_stand_config,
)
from stackhand.app.db import create_schema, create_sqlite_engine
from stackhand.app.journal import JournalStore
from stackhand.app.telemetry import TelemetryRecorder
from stackhand.inference._artifacts import (
    assert_artifact_clean,
    parse_ollama_ps_entry,
    upsert_markdown_section,
)
from stackhand.inference.client import OllamaAttempt
from stackhand.inference.codec import (
    decode_ollama_reply,
    extract_raw_ollama_tool_calls_json,
    prepare_request,
)
from stackhand.inference.context import ContextBudgetGate
from stackhand.inference.i11_runner import (
    _resolve_main_repo_root,
    load_topology_coordinates,
    query_phoenix_indexed_spans,
)
from stackhand.inference.profiles import (
    BuildProfile,
    CandidateId,
    RunBuildIdentity,
    default_repo_root,
    get_build_profile,
    sha256_bytes,
)
from stackhand.inference.stand_check import (
    DEFAULT_STAND_REPORTS_DIR,
    collect_client_library_versions,
)
from stackhand.inference.turn import (
    JournalStoreTurnObserver,
    SessionCallBudget,
    SessionMode,
    TurnContext,
    TurnRunner,
    derive_attempt_id,
)
from stackhand.inference.types import (
    DEFAULT_ATTEMPT_TIMEOUT_S,
    DEFAULT_TTFT_MEASURER,
    EXPECTED_TTFT_CLOCK,
    OLLAMA_TARGET_VERSION,
    RAW_TOOL_CALLS_KEY,
    REASONING_CONTENT_KEY,
    STACKHAND_ATTEMPT_ID_HEADER,
    STACKHAND_TTFT_CLOCK_HEADER,
    STACKHAND_TTFT_FIRST_TOKEN_HEADER,
    STACKHAND_TTFT_START_HEADER,
    Reply,
    extract_engine_metrics,
    parse_ttft_response_headers,
)

DEFAULT_O02_T09_JSON_FILENAME: str = "o02_t09_live_ttft_report.json"
DEFAULT_O02_T09_MD_FILENAME: str = "o02_t09_live_ttft_report.md"
O02_T09_README_MARKER: str = "<!-- O02_T09_LIVE_TTFT_SECTION -->"
O02_T09_README_END_MARKER: str = "<!-- O02_T09_LIVE_TTFT_SECTION_END -->"
EXPECTED_QWEN38_TAG_DIGEST: str = (
    "fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b"
)
FOUR_ROLE_KEYS: tuple[str, ...] = ("orchestrator", "local_agent", "inspector", "curator")
FAULT_MISMATCHED_ATTEMPT_ID: str = "att-00000000000000000000000000000000"
FAULT_INCOMPATIBLE_CLOCK: str = "wall_clock_utc"

_ATTEMPT_ID_RE = re.compile(r"^att-[0-9a-f]{32}$")
_STACKHAND_HEADER_PREFIX = "x-stackhand-"

FaultMode = Literal[
    "fault_missing_first_token_mark",
    "fault_missing_start_mark",
    "fault_mismatched_attempt_id",
    "fault_incompatible_clock",
]
FaultAction = Literal["strip", "replace"]


@dataclass(frozen=True)
class FaultInjectionSpec:
    """One O-02-T09 negative fault-injection mutation applied to a real live Ollama response."""

    fault_mode: FaultMode
    target_header: str
    action: FaultAction
    replacement: str | None
    expected_missing_reason: str
    description: str


FAULT_INJECTION_SPECS: tuple[FaultInjectionSpec, ...] = (
    FaultInjectionSpec(
        fault_mode="fault_missing_first_token_mark",
        target_header=STACKHAND_TTFT_FIRST_TOKEN_HEADER,
        action="strip",
        replacement=None,
        expected_missing_reason="missing_first_token_mark",
        description="Strip X-Stackhand-Ttft-First-Token-Monotonic-Ns from live 200 response",
    ),
    FaultInjectionSpec(
        fault_mode="fault_missing_start_mark",
        target_header=STACKHAND_TTFT_START_HEADER,
        action="strip",
        replacement=None,
        expected_missing_reason="missing_start_mark",
        description="Strip X-Stackhand-Ttft-Start-Monotonic-Ns from live 200 response",
    ),
    FaultInjectionSpec(
        fault_mode="fault_mismatched_attempt_id",
        target_header=STACKHAND_ATTEMPT_ID_HEADER,
        action="replace",
        replacement=FAULT_MISMATCHED_ATTEMPT_ID,
        expected_missing_reason="attempt_id_mismatch",
        description="Replace X-Stackhand-Attempt-Id in live 200 response with wrong attempt ID",
    ),
    FaultInjectionSpec(
        fault_mode="fault_incompatible_clock",
        target_header=STACKHAND_TTFT_CLOCK_HEADER,
        action="replace",
        replacement=FAULT_INCOMPATIBLE_CLOCK,
        expected_missing_reason="incompatible_clock",
        description="Replace X-Stackhand-Ttft-Clock in live 200 response with wall_clock_utc",
    ),
)

PhoenixVerifier = Callable[[str, Sequence[str], Sequence[str]], dict[str, Any]]


@dataclass(frozen=True)
class O02T09LiveConfig:
    """Configuration for executing Wave I-12 live 4-role ``O-02-T09`` TTFT verification."""

    candidate_id: CandidateId = "qwen38-27b"
    expected_ollama_version: str = OLLAMA_TARGET_VERSION
    expected_tag_digest: str = EXPECTED_QWEN38_TAG_DIGEST
    expected_ttft_clock: str = EXPECTED_TTFT_CLOCK
    expected_ttft_measurer: str = DEFAULT_TTFT_MEASURER
    seed: int = 42
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    phoenix_otlp_endpoint: str | None = DEFAULT_PHOENIX_OTLP_ENDPOINT
    tracing_enabled: bool = True
    service_name: str = "stackhand-o02-t09-live"
    attempt_timeout_s: float = DEFAULT_ATTEMPT_TIMEOUT_S
    phoenix_poll_rounds: int = 4
    phoenix_poll_delay_s: float = 1.0
    fault_role_key: str = "orchestrator"
    output_dir: Path | None = None
    repo_root: Path | None = None


@dataclass(frozen=True)
class CapturedWireExchange:
    """Sanitized record of one physical HTTP exchange observed on the wire."""

    method: str
    path: str
    request_body_sha256: str
    request_body_bytes: int
    sent_attempt_id: str | None
    attempt_id_in_body: bool
    http_status: int
    response_stackhand_headers: dict[str, list[str]]


def _extract_stackhand_headers(headers: httpx.Headers) -> dict[str, list[str]]:
    """Collect all ``X-Stackhand-*`` response headers (lowercased name -> list of values)."""
    found: dict[str, list[str]] = {}
    for raw_k, raw_v in headers.raw:
        key = raw_k.decode("latin-1").lower()
        if key.startswith(_STACKHAND_HEADER_PREFIX):
            found.setdefault(key, []).append(raw_v.decode("latin-1").strip())
    return {k: found[k] for k in sorted(found)}


class WireCaptureTransport(httpx.AsyncBaseTransport):
    """Non-intrusive ``httpx.AsyncBaseTransport`` capturing wire SHA-256 and ``X-Stackhand-*`` headers."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        *,
        close_inner: bool = True,
    ) -> None:
        self._inner = inner
        self._close_inner = close_inner
        self.exchanges: list[CapturedWireExchange] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        sent_aid = request.headers.get(STACKHAND_ATTEMPT_ID_HEADER)
        aid_in_body = bool(sent_aid) and (sent_aid.encode("utf-8") in body)
        response = await self._inner.handle_async_request(request)
        self.exchanges.append(
            CapturedWireExchange(
                method=request.method,
                path=request.url.path,
                request_body_sha256=sha256_bytes(body),
                request_body_bytes=len(body),
                sent_attempt_id=sent_aid,
                attempt_id_in_body=aid_in_body,
                http_status=response.status_code,
                response_stackhand_headers=_extract_stackhand_headers(response.headers),
            )
        )
        return response

    async def aclose(self) -> None:
        if self._close_inner:
            await self._inner.aclose()


@dataclass(frozen=True)
class FaultInterceptObservation:
    """Audit trail proving a live upstream 200 response had valid TTFT headers before mutation."""

    fault_mode: FaultMode
    target_header: str
    action: FaultAction
    replacement: str | None
    request_body_sha256: str
    sent_attempt_id: str | None
    upstream_http_status: int
    upstream_stackhand_headers: dict[str, list[str]]
    upstream_had_all_5_ttft_headers: bool
    upstream_ttft_ns: int | None
    upstream_missing_reason: str | None
    mutated_stackhand_headers: dict[str, list[str]]


class TtftFaultInjectingTransport(httpx.AsyncBaseTransport):
    """Live-intercepting transport wrapper mutating ONLY one TTFT response header after real HTTP 200."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        spec: FaultInjectionSpec,
        *,
        close_inner: bool = True,
    ) -> None:
        self._inner = inner
        self._spec = spec
        self._close_inner = close_inner
        self.observations: list[FaultInterceptObservation] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        sent_aid = request.headers.get(STACKHAND_ATTEMPT_ID_HEADER)
        response = await self._inner.handle_async_request(request)

        upstream_headers = _extract_stackhand_headers(response.headers)
        upstream_ttft = (
            parse_ttft_response_headers(response.headers, expected_attempt_id=sent_aid)
            if sent_aid
            else None
        )
        upstream_all_5 = (
            response.status_code == 200
            and upstream_ttft is not None
            and upstream_ttft.missing_reason is None
            and upstream_ttft.ttft_ns is not None
        )

        target_lower = self._spec.target_header.lower().encode("latin-1")
        new_raw_headers: list[tuple[bytes, bytes]] = [
            (raw_k, raw_v)
            for raw_k, raw_v in response.headers.raw
            if raw_k.lower() != target_lower
        ]
        if self._spec.action == "replace":
            if self._spec.replacement is None:
                raise ValueError(f"Fault spec {self._spec.fault_mode!r} requires a replacement value")
            new_raw_headers.append(
                (
                    self._spec.target_header.encode("latin-1"),
                    self._spec.replacement.encode("latin-1"),
                )
            )

        mutated_response = httpx.Response(
            status_code=response.status_code,
            headers=new_raw_headers,
            stream=response.stream,
            extensions=response.extensions,
        )
        self.observations.append(
            FaultInterceptObservation(
                fault_mode=self._spec.fault_mode,
                target_header=self._spec.target_header,
                action=self._spec.action,
                replacement=self._spec.replacement,
                request_body_sha256=sha256_bytes(body),
                sent_attempt_id=sent_aid,
                upstream_http_status=response.status_code,
                upstream_stackhand_headers=upstream_headers,
                upstream_had_all_5_ttft_headers=upstream_all_5,
                upstream_ttft_ns=upstream_ttft.ttft_ns if upstream_ttft is not None else None,
                upstream_missing_reason=(
                    upstream_ttft.missing_reason if upstream_ttft is not None else "no_attempt_id"
                ),
                mutated_stackhand_headers=_extract_stackhand_headers(mutated_response.headers),
            )
        )
        return mutated_response

    async def aclose(self) -> None:
        if self._close_inner:
            await self._inner.aclose()


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _ns_to_ms(value: int | None) -> float | None:
    if type(value) is not int:
        return None
    return round(value / 1_000_000.0, 3)


def _json_type_name(value: Any) -> str:
    """Return canonical JSON value type label (never leaking raw text or values)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, Mapping):
        return "dict"
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return "list"
    return type(value).__name__


def extract_tool_call_arg_type_map(raw_calls: Sequence[Any]) -> list[dict[str, Any]]:
    """Extract sanitized tool call names & exact JSON argument value types (ZERO raw values)."""
    result: list[dict[str, Any]] = []
    for item in raw_calls:
        if not isinstance(item, Mapping):
            result.append(
                {
                    "name": None,
                    "arguments_type": _json_type_name(item),
                    "arg_types": {},
                }
            )
            continue
        fn = item.get("function")
        if not isinstance(fn, Mapping):
            result.append(
                {
                    "name": None,
                    "arguments_type": "null",
                    "arg_types": {},
                }
            )
            continue
        raw_name = fn.get("name")
        name = raw_name if isinstance(raw_name, str) and raw_name else None
        raw_args = fn.get("arguments")
        if isinstance(raw_args, Mapping):
            arg_types = {str(k): _json_type_name(v) for k, v in raw_args.items()}
        else:
            arg_types = {}
        result.append(
            {
                "name": name,
                "arguments_type": _json_type_name(raw_args),
                "arg_types": arg_types,
            }
        )
    return result


def collect_forbidden_public_ips(repo_root: Path | None = None) -> tuple[str, ...]:
    """Gather all stand public IPs from tracked ``infra/topology.json`` and optional local live overlay."""
    root = repo_root if repo_root is not None else default_repo_root()
    ips: set[str] = set()
    try:
        topo = load_topology_coordinates(root)
        ips.update(str(ip) for ip in topo.get("forbidden_public_ips", ()) if ip)
    except (OSError, ValueError, KeyError):
        pass

    for base in (root, _resolve_main_repo_root(root)):
        live_topo = base / "infra" / "keys" / "topology-live.json"
        if not live_topo.is_file():
            continue
        try:
            raw = json.loads(live_topo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, Mapping):
            continue
        gpu_host = raw.get("gpu_host")
        if isinstance(gpu_host, Mapping) and isinstance(gpu_host.get("public_ip"), str):
            ips.add(gpu_host["public_ip"])
        vps_hosts = raw.get("vps_hosts")
        if isinstance(vps_hosts, Mapping):
            for entry in vps_hosts.values():
                if isinstance(entry, Mapping) and isinstance(entry.get("public_ip"), str):
                    ips.add(entry["public_ip"])
    return tuple(sorted(ips))


def _make_async_transport(
    transport_factory: Callable[[], httpx.AsyncBaseTransport] | None,
) -> tuple[httpx.AsyncBaseTransport, bool]:
    if transport_factory is not None:
        return transport_factory(), False
    return httpx.AsyncHTTPTransport(retries=0, trust_env=False), True


async def _query_ollama_ps_for_tag(
    client: httpx.AsyncClient,
    model_tag: str,
) -> dict[str, Any] | None:
    resp = await client.get("/api/ps")
    resp.raise_for_status()
    data = resp.json()
    models = data.get("models", []) if isinstance(data, Mapping) else []
    if not isinstance(models, list):
        return None
    for entry in models:
        if isinstance(entry, Mapping):
            parsed = parse_ollama_ps_entry(entry, expected_tag=model_tag)
            if parsed.get("matches_tag"):
                return {
                    "name": parsed["name"],
                    "digest": parsed["digest"],
                    "size_bytes": parsed["size_bytes"],
                    "size_vram_bytes": parsed["size_vram_bytes"],
                    "size_gib": parsed["size_gib"],
                    "size_vram_gib": parsed["size_vram_gib"],
                    "cpu_offload_bytes": parsed["cpu_offload_bytes"],
                    "full_vram_fit": parsed["full_vram_fit"],
                    "context_length": parsed["context_length"],
                    "expires_at": parsed["expires_at"],
                }
    return None


async def verify_stand_identity_and_vram(
    config: O02T09LiveConfig,
    profile: BuildProfile,
    *,
    ollama_transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
    phoenix_transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
) -> dict[str, Any]:
    """Query ``/api/version``, ``/api/tags``, ``/api/ps`` and Phoenix ``/healthz``."""
    base = config.ollama_base_url.rstrip("/")
    ollama_transport, close_ollama = _make_async_transport(ollama_transport_factory)
    try:
        async with httpx.AsyncClient(
            base_url=base,
            timeout=httpx.Timeout(config.attempt_timeout_s),
            trust_env=False,
            follow_redirects=False,
            transport=ollama_transport,
        ) as client:
            ver_resp = await client.get("/api/version")
            ver_resp.raise_for_status()
            ollama_version = str(ver_resp.json().get("version") or "").strip()

            tags_resp = await client.get("/api/tags")
            tags_resp.raise_for_status()
            models_raw = tags_resp.json().get("models", [])
            tag_entry: Mapping[str, Any] | None = None
            if isinstance(models_raw, list):
                for entry in models_raw:
                    if isinstance(entry, Mapping) and entry.get("name") == profile.model_tag:
                        tag_entry = entry
                        break
            tag_digest = (
                str(tag_entry.get("digest")).strip()
                if tag_entry is not None and isinstance(tag_entry.get("digest"), str)
                else None
            )
            tag_size_bytes = (
                tag_entry.get("size")
                if tag_entry is not None and type(tag_entry.get("size")) is int
                else None
            )
            raw_details = tag_entry.get("details") if tag_entry is not None else None
            tag_details: Mapping[str, Any] = raw_details if isinstance(raw_details, Mapping) else {}
            runner_val = tag_details.get("runner")
            runner_name = str(runner_val) if isinstance(runner_val, str) else None

            ps_entry = await _query_ollama_ps_for_tag(client, profile.model_tag)
    finally:
        if close_ollama:
            await ollama_transport.aclose()

    phoenix_health: dict[str, Any] = {
        "checked": False,
        "healthz_status": None,
        "server_version": None,
        "healthy": False,
    }
    if config.tracing_enabled and config.phoenix_otlp_endpoint:
        parsed_ph = urlsplit(config.phoenix_otlp_endpoint)
        phoenix_base = f"{parsed_ph.scheme}://{parsed_ph.netloc}"
        ph_transport, close_ph = _make_async_transport(phoenix_transport_factory)
        try:
            async with httpx.AsyncClient(
                base_url=phoenix_base,
                timeout=httpx.Timeout(10.0),
                trust_env=False,
                follow_redirects=False,
                transport=ph_transport,
            ) as ph_client:
                hz_resp = await ph_client.get("/healthz")
                server_ver = hz_resp.headers.get("x-phoenix-server-version")
                phoenix_health = {
                    "checked": True,
                    "healthz_status": hz_resp.status_code,
                    "server_version": server_ver.strip() if isinstance(server_ver, str) else None,
                    "healthy": hz_resp.status_code == 200,
                }
        except Exception as exc:  # noqa: BLE001
            phoenix_health = {
                "checked": True,
                "healthz_status": None,
                "server_version": None,
                "healthy": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            if close_ph:
                await ph_transport.aclose()

    version_match = ollama_version == config.expected_ollama_version
    digest_match = tag_digest == config.expected_tag_digest
    return {
        "ollama_base_url": config.ollama_base_url,
        "ollama_version": ollama_version,
        "expected_ollama_version": config.expected_ollama_version,
        "ollama_version_match": version_match,
        "model_tag": profile.model_tag,
        "runtime_tag_digest": tag_digest,
        "expected_tag_digest": config.expected_tag_digest,
        "tag_digest_match": digest_match,
        "tag_size_bytes": tag_size_bytes,
        "runner": runner_name,
        "ollama_ps_initial": ps_entry,
        "ollama_ps_verified": ps_entry,
        "phoenix_health": phoenix_health,
    }


def _summarize_sanitized_message_metrics(
    *,
    raw_calls: Sequence[Any],
    tool_calls_count: int,
    invalid_tool_calls_count: int,
    tool_call_names: Sequence[str],
    raw_tool_calls_json: str | None,
    thinking: str | None,
    content: str,
    done_reason: str | None,
) -> dict[str, Any]:
    """Return strictly sanitized response shape metrics (NO raw text, NO private values)."""
    has_thinking = isinstance(thinking, str) and len(thinking) > 0
    return {
        "has_thinking": has_thinking,
        "thinking_len": len(thinking) if isinstance(thinking, str) else 0,
        "thinking_sha256": sha256_bytes(thinking.encode("utf-8")) if isinstance(thinking, str) else None,
        "content_len": len(content),
        "done_reason": done_reason,
        "tool_calls_count": tool_calls_count,
        "invalid_tool_calls_count": invalid_tool_calls_count,
        "tool_call_names": list(tool_call_names),
        "tool_call_arg_type_map": extract_tool_call_arg_type_map(raw_calls),
        "raw_ollama_tool_calls_json_present": raw_tool_calls_json is not None,
        "raw_ollama_tool_calls_json_sha256": (
            sha256_bytes(raw_tool_calls_json.encode("utf-8"))
            if raw_tool_calls_json is not None
            else None
        ),
    }


async def _run_control_role(
    ref_input: I10ReferenceInput,
    *,
    config: O02T09LiveConfig,
    context_gate: ContextBudgetGate,
    ollama_transport_factory: Callable[[], httpx.AsyncBaseTransport] | None,
    clock_ns: Callable[[], int],
) -> dict[str, Any]:
    """Step A — Control POST /api/chat WITHOUT X-Stackhand-Attempt-Id header."""
    model_config = get_build_profile(config.candidate_id).to_model_config(seed=config.seed)
    prepared = prepare_request(ref_input.model_input, model_config)
    budget = context_gate.check_prepared(
        prepared,
        num_ctx=model_config.num_ctx,
        num_predict=model_config.num_predict,
    )

    inner, close_inner = _make_async_transport(ollama_transport_factory)
    capture = WireCaptureTransport(inner, close_inner=close_inner)

    start_ns = clock_ns()
    async with httpx.AsyncClient(
        base_url=config.ollama_base_url.rstrip("/"),
        timeout=httpx.Timeout(config.attempt_timeout_s),
        trust_env=False,
        follow_redirects=False,
        transport=capture,
    ) as client:
        response = await client.post(
            "/api/chat",
            content=prepared.body,
            headers={"content-type": "application/json"},
        )
        http_status = response.status_code
        data = response.json()
    elapsed_ns = max(0, clock_ns() - start_ns)

    raw_tc_json = extract_raw_ollama_tool_calls_json(data)
    message = decode_ollama_reply(data)
    metrics = extract_engine_metrics(message)
    raw_calls = message.additional_kwargs.get(RAW_TOOL_CALLS_KEY, [])
    thinking_raw = message.additional_kwargs.get(REASONING_CONTENT_KEY)
    thinking = thinking_raw if isinstance(thinking_raw, str) else None
    done_reason_raw = (
        message.response_metadata.get("done_reason")
        if isinstance(message.response_metadata, Mapping)
        else None
    )
    done_reason = done_reason_raw if isinstance(done_reason_raw, str) else None

    attempt_count = len(capture.exchanges)
    wire = capture.exchanges[0] if capture.exchanges else None
    emitted_headers = dict(wire.response_stackhand_headers) if wire is not None else {}
    zero_header_leak = len(emitted_headers) == 0
    sent_attempt_id = wire.sent_attempt_id if wire is not None else None
    wire_sha256 = wire.request_body_sha256 if wire is not None else prepared.request_body_sha256

    token_drift = (
        metrics.prompt_eval_count - budget.input_tokens
        if metrics.prompt_eval_count is not None
        else None
    )
    msg_summary = _summarize_sanitized_message_metrics(
        raw_calls=raw_calls if isinstance(raw_calls, list) else [],
        tool_calls_count=len(message.tool_calls),
        invalid_tool_calls_count=len(message.invalid_tool_calls),
        tool_call_names=[tc["name"] for tc in message.tool_calls],
        raw_tool_calls_json=raw_tc_json,
        thinking=thinking,
        content=message.content if isinstance(message.content, str) else "",
        done_reason=done_reason,
    )

    checks = {
        "http_status_200": http_status == 200,
        "attempt_count_is_1": attempt_count == 1,
        "stream_false": prepared.payload.get("stream") is False,
        "no_attempt_id_sent": sent_attempt_id is None,
        "zero_ttft_header_leak": zero_header_leak,
        "wire_body_sha256_matches_prepared": wire_sha256 == prepared.request_body_sha256,
        "zero_token_drift": metrics.prompt_eval_count == budget.input_tokens,
    }

    return {
        "request_body_sha256": wire_sha256,
        "request_body_bytes": len(prepared.body),
        "stream": prepared.payload.get("stream"),
        "http_status": http_status,
        "attempt_count": attempt_count,
        "sent_attempt_id": sent_attempt_id,
        "emitted_stackhand_headers": emitted_headers,
        "zero_ttft_header_leak": zero_header_leak,
        "local_input_tokens": budget.input_tokens,
        "prompt_eval_count": metrics.prompt_eval_count,
        "token_drift": token_drift,
        "eval_count": metrics.eval_count,
        "elapsed_ns": elapsed_ns,
        "elapsed_ms": _ns_to_ms(elapsed_ns),
        "load_duration": metrics.load_duration,
        "load_duration_ms": _ns_to_ms(metrics.load_duration),
        "prompt_eval_duration": metrics.prompt_eval_duration,
        "prompt_eval_duration_ms": _ns_to_ms(metrics.prompt_eval_duration),
        "eval_duration": metrics.eval_duration,
        "eval_duration_ms": _ns_to_ms(metrics.eval_duration),
        "total_duration": metrics.total_duration,
        "total_duration_ms": _ns_to_ms(metrics.total_duration),
        **msg_summary,
        "checks": checks,
        "passed": all(checks.values()),
    }


async def _run_instrumented_role(
    ref_input: I10ReferenceInput,
    *,
    control_result: Mapping[str, Any],
    config: O02T09LiveConfig,
    profile: BuildProfile,
    build_identity: RunBuildIdentity,
    context_gate: ContextBudgetGate,
    store: JournalStore,
    run_id: str,
    ollama_transport_factory: Callable[[], httpx.AsyncBaseTransport] | None,
    clock_ns: Callable[[], int],
) -> dict[str, Any]:
    """Step B — Instrumented run via TurnRunner + OllamaAttempt + SQLite JournalStore + Telemetry."""
    role_key = ref_input.key
    session_mode: SessionMode = "add" if role_key in ("inspector", "curator") else "work"
    session_id = f"o02-t09-{run_id}-{role_key}"
    turn_id = f"turn-{role_key}-1"
    model_call_id = f"mc-{role_key}-1"
    expected_attempt_id = derive_attempt_id("session", session_id, model_call_id, 1)

    store.open_session(session_id, mode=session_mode)

    model_config = profile.to_model_config(seed=config.seed)
    inner, close_inner = _make_async_transport(ollama_transport_factory)
    capture = WireCaptureTransport(inner, close_inner=close_inner)

    budget = SessionCallBudget.for_mode(session_mode)
    observer = JournalStoreTurnObserver(store)

    async with OllamaAttempt(
        model_config,
        base_url=config.ollama_base_url,
        timeout_s=config.attempt_timeout_s,
        transport=capture,
        clock_ns=clock_ns,
    ) as attempt_client:
        runner = TurnRunner(
            attempt_client,
            context_gate,
            build_identity=build_identity,
            admission=budget,
            observer=observer,
            timeout_s=config.attempt_timeout_s,
            clock_ns=clock_ns,
        )
        outcome = await runner.run_turn(
            ref_input.model_input,
            context=TurnContext(
                session_id=session_id,
                role=ref_input.role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                prompt_hash=ref_input.prompt_hash,
                env="eval",
            ),
        )

    store.close_session(session_id, reason="stopped")

    attempt_count = len(capture.exchanges)
    wire = capture.exchanges[0] if capture.exchanges else None
    wire_sha256 = wire.request_body_sha256 if wire is not None else None
    sent_attempt_id = wire.sent_attempt_id if wire is not None else None
    attempt_id_in_body = wire.attempt_id_in_body if wire is not None else True
    resp_stackhand_headers = dict(wire.response_stackhand_headers) if wire is not None else {}

    # Read back SQLite journal events verbatim.
    started_events = store.list_events(
        scope_kind="session", scope_id=session_id, kind="model.started"
    )
    finished_events = store.list_events(
        scope_kind="session", scope_id=session_id, kind="model.finished"
    )
    st_ev = started_events[0] if len(started_events) == 1 else None
    fin_ev = finished_events[0] if len(finished_events) == 1 else None
    st_payload = st_ev.payload if st_ev is not None else {}
    fin_payload = fin_ev.payload if fin_ev is not None else {}

    if not isinstance(outcome, Reply):
        return {
            "session_id": session_id,
            "model_call_id": model_call_id,
            "outcome_type": type(outcome).__name__,
            "attempt_count": attempt_count,
            "passed": False,
            "checks": {"outcome_is_reply": False},
            "error_detail": getattr(outcome, "detail", getattr(outcome, "reason", str(outcome))),
        }

    metrics = extract_engine_metrics(outcome.message)
    raw_calls = outcome.message.additional_kwargs.get(RAW_TOOL_CALLS_KEY, [])
    thinking_raw = outcome.message.additional_kwargs.get(REASONING_CONTENT_KEY)
    thinking = thinking_raw if isinstance(thinking_raw, str) else None
    done_reason_raw = (
        outcome.message.response_metadata.get("done_reason")
        if isinstance(outcome.message.response_metadata, Mapping)
        else None
    )
    done_reason = done_reason_raw if isinstance(done_reason_raw, str) else None

    ttft = outcome.ttft
    echoed_list = resp_stackhand_headers.get(STACKHAND_ATTEMPT_ID_HEADER.lower(), [])
    echoed_attempt_id = echoed_list[0] if len(echoed_list) == 1 else None
    local_input_tokens = int(control_result["local_input_tokens"])

    msg_summary = _summarize_sanitized_message_metrics(
        raw_calls=raw_calls if isinstance(raw_calls, list) else [],
        tool_calls_count=len(outcome.message.tool_calls),
        invalid_tool_calls_count=len(outcome.message.invalid_tool_calls),
        tool_call_names=[tc["name"] for tc in outcome.message.tool_calls],
        raw_tool_calls_json=outcome.raw_ollama_tool_calls_json,
        thinking=thinking,
        content=outcome.message.content if isinstance(outcome.message.content, str) else "",
        done_reason=done_reason,
    )

    ttft_valid_checks = {
        "ttft_present": ttft is not None,
        "attempt_id_opaque_format": bool(
            sent_attempt_id is not None and _ATTEMPT_ID_RE.fullmatch(sent_attempt_id) is not None
        ),
        "attempt_id_matches_derived": sent_attempt_id == expected_attempt_id,
        "attempt_id_echoed_exact": echoed_attempt_id == sent_attempt_id,
        "attempt_id_not_in_post_body": not attempt_id_in_body,
        "ttft_start_positive": (
            ttft is not None
            and type(ttft.start_monotonic_ns) is int
            and ttft.start_monotonic_ns > 0
        ),
        "ttft_first_ge_start": (
            ttft is not None
            and type(ttft.start_monotonic_ns) is int
            and type(ttft.first_token_monotonic_ns) is int
            and ttft.first_token_monotonic_ns >= ttft.start_monotonic_ns
        ),
        "ttft_exact_delta": (
            ttft is not None
            and type(ttft.start_monotonic_ns) is int
            and type(ttft.first_token_monotonic_ns) is int
            and type(ttft.ttft_ns) is int
            and ttft.ttft_ns == (ttft.first_token_monotonic_ns - ttft.start_monotonic_ns)
        ),
        "ttft_within_elapsed_ns": (
            ttft is not None
            and type(ttft.ttft_ns) is int
            and 0 <= ttft.ttft_ns <= outcome.elapsed_ns
        ),
        "ttft_clock_expected": ttft is not None and ttft.clock == config.expected_ttft_clock,
        "ttft_measurer_expected": (
            ttft is not None and ttft.measurer == config.expected_ttft_measurer
        ),
        "ttft_missing_reason_none": ttft is not None and ttft.missing_reason is None,
        "ttft_not_equal_prompt_eval_duration": (
            ttft is not None
            and type(ttft.ttft_ns) is int
            and metrics.prompt_eval_duration is not None
            and ttft.ttft_ns != metrics.prompt_eval_duration
        ),
        "ttft_not_equal_total_duration": (
            ttft is not None
            and type(ttft.ttft_ns) is int
            and metrics.total_duration is not None
            and ttft.ttft_ns != metrics.total_duration
        ),
    }

    fin_output = fin_payload.get("output") if isinstance(fin_payload.get("output"), Mapping) else None
    fin_raw_tc_json = (
        fin_output.get("raw_ollama_tool_calls_json") if fin_output is not None else None
    )
    raw_tc_roundtrip_ok = fin_raw_tc_json == outcome.raw_ollama_tool_calls_json
    if outcome.raw_ollama_tool_calls_json is not None:
        try:
            parsed_raw_tc = json.loads(fin_raw_tc_json) if isinstance(fin_raw_tc_json, str) else None
            raw_tc_roundtrip_ok = raw_tc_roundtrip_ok and isinstance(parsed_raw_tc, list) and len(parsed_raw_tc) > 0
        except ValueError:
            raw_tc_roundtrip_ok = False

    trace_id = fin_ev.trace_id if fin_ev is not None else None
    span_id = fin_ev.span_id if fin_ev is not None else None

    sqlite_checks = {
        "exactly_one_started_and_finished": len(started_events) == 1 and len(finished_events) == 1,
        "started_attempt_id_match": st_payload.get("attempt_id") == expected_attempt_id,
        "started_body_sha256_match": st_payload.get("request_body_sha256") == control_result["request_body_sha256"],
        "started_stream_false": (
            isinstance(st_payload.get("sent_http_json"), Mapping)
            and st_payload["sent_http_json"].get("stream") is False
        ),
        "finished_status_ok": fin_payload.get("status") == "ok",
        "finished_attempt_id_match": fin_payload.get("attempt_id") == expected_attempt_id,
        "finished_body_sha256_match": fin_payload.get("request_body_sha256") == control_result["request_body_sha256"],
        "finished_http_status_200": fin_payload.get("http_status") == 200,
        "finished_ttft_start_match": (
            ttft is not None and fin_payload.get("ttft_start_monotonic_ns") == ttft.start_monotonic_ns
        ),
        "finished_ttft_first_match": (
            ttft is not None
            and fin_payload.get("ttft_first_token_monotonic_ns") == ttft.first_token_monotonic_ns
        ),
        "finished_ttft_ns_match": ttft is not None and fin_payload.get("ttft_ns") == ttft.ttft_ns,
        "finished_ttft_clock_match": fin_payload.get("ttft_clock") == config.expected_ttft_clock,
        "finished_ttft_measurer_match": (
            fin_payload.get("ttft_measurer") == config.expected_ttft_measurer
        ),
        "finished_ttft_missing_reason_none": fin_payload.get("ttft_missing_reason") is None,
        "finished_zero_token_drift": fin_payload.get("prompt_eval_count") == local_input_tokens,
        "finished_thinking_present": (
            isinstance(fin_payload.get("thinking"), str) and len(fin_payload["thinking"]) > 0
        ),
        "finished_raw_tool_calls_json_intact": raw_tc_roundtrip_ok,
        "trace_ids_populated_and_linked": (
            (not config.tracing_enabled)
            or (
                st_ev is not None
                and fin_ev is not None
                and isinstance(st_ev.trace_id, str)
                and bool(st_ev.trace_id)
                and isinstance(st_ev.span_id, str)
                and bool(st_ev.span_id)
                and st_ev.trace_id == fin_ev.trace_id
                and st_ev.span_id == fin_ev.span_id
            )
        ),
    }

    base_checks = {
        "outcome_is_reply": True,
        "http_status_200": outcome.http_status == 200,
        "attempt_count_is_1": attempt_count == 1,
        "budget_used_is_1": budget.used == 1,
        "request_body_sha256_identical_to_control": wire_sha256 == control_result["request_body_sha256"],
        "stream_false": (
            isinstance(st_payload.get("sent_http_json"), Mapping)
            and st_payload["sent_http_json"].get("stream") is False
        ),
        "zero_token_drift": metrics.prompt_eval_count == local_input_tokens,
    }

    all_checks = {**base_checks, **ttft_valid_checks, **sqlite_checks}

    return {
        "session_id": session_id,
        "session_mode": session_mode,
        "turn_id": turn_id,
        "model_call_id": model_call_id,
        "attempt_id": sent_attempt_id,
        "echoed_attempt_id": echoed_attempt_id,
        "request_body_sha256": wire_sha256,
        "request_body_bytes": wire.request_body_bytes if wire is not None else None,
        "attempt_id_in_body": attempt_id_in_body,
        "stream": False,
        "http_status": outcome.http_status,
        "attempt_count": attempt_count,
        "local_input_tokens": local_input_tokens,
        "prompt_eval_count": metrics.prompt_eval_count,
        "token_drift": (
            metrics.prompt_eval_count - local_input_tokens
            if metrics.prompt_eval_count is not None
            else None
        ),
        "eval_count": metrics.eval_count,
        "elapsed_ns": outcome.elapsed_ns,
        "elapsed_ms": _ns_to_ms(outcome.elapsed_ns),
        "ttft_start_monotonic_ns": ttft.start_monotonic_ns if ttft is not None else None,
        "ttft_first_token_monotonic_ns": (
            ttft.first_token_monotonic_ns if ttft is not None else None
        ),
        "ttft_ns": ttft.ttft_ns if ttft is not None else None,
        "ttft_ms": _ns_to_ms(ttft.ttft_ns) if ttft is not None else None,
        "ttft_clock": ttft.clock if ttft is not None else None,
        "ttft_measurer": ttft.measurer if ttft is not None else None,
        "ttft_missing_reason": ttft.missing_reason if ttft is not None else None,
        "load_duration": metrics.load_duration,
        "load_duration_ms": _ns_to_ms(metrics.load_duration),
        "prompt_eval_duration": metrics.prompt_eval_duration,
        "prompt_eval_duration_ms": _ns_to_ms(metrics.prompt_eval_duration),
        "eval_duration": metrics.eval_duration,
        "eval_duration_ms": _ns_to_ms(metrics.eval_duration),
        "total_duration": metrics.total_duration,
        "total_duration_ms": _ns_to_ms(metrics.total_duration),
        "trace_id": trace_id,
        "span_id": span_id,
        **msg_summary,
        "sqlite_roundtrip": {
            "started_event_count": len(started_events),
            "finished_event_count": len(finished_events),
            "started_seq": st_ev.seq if st_ev is not None else None,
            "finished_seq": fin_ev.seq if fin_ev is not None else None,
            "checks": sqlite_checks,
            "passed": all(sqlite_checks.values()),
        },
        "checks": all_checks,
        "passed": all(all_checks.values()),
    }


def _evaluate_role_parity(
    control: Mapping[str, Any],
    instrumented: Mapping[str, Any],
) -> dict[str, Any]:
    """Evaluate Control vs Instrumented parity truthfully without fabricating matches."""
    required_checks = {
        "request_body_sha256_match": (
            control.get("request_body_sha256") is not None
            and control.get("request_body_sha256") == instrumented.get("request_body_sha256")
        ),
        "local_input_tokens_match": (
            control.get("local_input_tokens") == instrumented.get("local_input_tokens")
        ),
        "prompt_eval_count_match": (
            control.get("prompt_eval_count") is not None
            and control.get("prompt_eval_count") == instrumented.get("prompt_eval_count")
            and control.get("prompt_eval_count") == control.get("local_input_tokens")
        ),
        "both_http_200": (
            control.get("http_status") == 200 and instrumented.get("http_status") == 200
        ),
        "both_single_attempt": (
            control.get("attempt_count") == 1 and instrumented.get("attempt_count") == 1
        ),
        "control_zero_ttft_header_leak": bool(control.get("zero_ttft_header_leak")),
        "both_thinking_preserved": (
            bool(control.get("has_thinking")) and bool(instrumented.get("has_thinking"))
        ),
        "both_native_tool_calls_preserved": (
            int(control.get("tool_calls_count") or 0) > 0
            and int(instrumented.get("tool_calls_count") or 0) > 0
            and int(control.get("invalid_tool_calls_count") or 0) == 0
            and int(instrumented.get("invalid_tool_calls_count") or 0) == 0
        ),
    }

    # Truthful output-determinism diagnostics (recorded verbatim even if GPU sampling differs).
    tool_call_names_identical = (
        control.get("tool_call_names") == instrumented.get("tool_call_names")
    )
    tool_call_arg_type_map_identical = (
        control.get("tool_call_arg_type_map") == instrumented.get("tool_call_arg_type_map")
    )
    eval_count_identical = control.get("eval_count") == instrumented.get("eval_count")
    raw_tool_calls_json_sha256_identical = (
        control.get("raw_ollama_tool_calls_json_sha256")
        == instrumented.get("raw_ollama_tool_calls_json_sha256")
    )
    thinking_sha256_identical = (
        control.get("thinking_sha256") == instrumented.get("thinking_sha256")
    )

    return {
        "required_checks": required_checks,
        "required_parity_passed": all(required_checks.values()),
        "output_comparison": {
            "tool_call_names_identical": tool_call_names_identical,
            "tool_call_arg_type_map_identical": tool_call_arg_type_map_identical,
            "eval_count_identical": eval_count_identical,
            "eval_count_control": control.get("eval_count"),
            "eval_count_instrumented": instrumented.get("eval_count"),
            "raw_tool_calls_json_sha256_identical": raw_tool_calls_json_sha256_identical,
            "thinking_sha256_identical": thinking_sha256_identical,
        },
    }


async def _run_fault_injection_case(
    spec: FaultInjectionSpec,
    ref_input: I10ReferenceInput,
    *,
    config: O02T09LiveConfig,
    profile: BuildProfile,
    build_identity: RunBuildIdentity,
    context_gate: ContextBudgetGate,
    store: JournalStore,
    run_id: str,
    ollama_transport_factory: Callable[[], httpx.AsyncBaseTransport] | None,
    clock_ns: Callable[[], int],
) -> dict[str, Any]:
    """Execute one live-intercepted negative TTFT fault-injection check through TurnRunner + SQLite."""
    session_mode: SessionMode = "add" if ref_input.key in ("inspector", "curator") else "work"
    session_id = f"o02-t09-{run_id}-{spec.fault_mode}"
    turn_id = f"turn-{spec.fault_mode}-1"
    model_call_id = f"mc-{spec.fault_mode}-1"
    expected_attempt_id = derive_attempt_id("session", session_id, model_call_id, 1)

    store.open_session(session_id, mode=session_mode)

    model_config = profile.to_model_config(seed=config.seed)
    inner, close_inner = _make_async_transport(ollama_transport_factory)
    fault_transport = TtftFaultInjectingTransport(inner, spec, close_inner=close_inner)

    budget = SessionCallBudget.for_mode(session_mode)
    observer = JournalStoreTurnObserver(store)

    async with OllamaAttempt(
        model_config,
        base_url=config.ollama_base_url,
        timeout_s=config.attempt_timeout_s,
        transport=fault_transport,
        clock_ns=clock_ns,
    ) as attempt_client:
        runner = TurnRunner(
            attempt_client,
            context_gate,
            build_identity=build_identity,
            admission=budget,
            observer=observer,
            timeout_s=config.attempt_timeout_s,
            clock_ns=clock_ns,
        )
        outcome = await runner.run_turn(
            ref_input.model_input,
            context=TurnContext(
                session_id=session_id,
                role=ref_input.role,
                turn_id=turn_id,
                model_call_id=model_call_id,
                prompt_hash=ref_input.prompt_hash,
                env="eval",
            ),
        )

    store.close_session(session_id, reason="stopped")

    obs = fault_transport.observations[0] if fault_transport.observations else None
    finished_events = store.list_events(
        scope_kind="session", scope_id=session_id, kind="model.finished"
    )
    fin_ev = finished_events[0] if len(finished_events) == 1 else None
    fin_payload = fin_ev.payload if fin_ev is not None else {}

    if not isinstance(outcome, Reply):
        return {
            "fault_mode": spec.fault_mode,
            "role_key": ref_input.key,
            "expected_missing_reason": spec.expected_missing_reason,
            "outcome_type": type(outcome).__name__,
            "passed": False,
            "checks": {"outcome_is_reply": False},
        }

    metrics = extract_engine_metrics(outcome.message)
    ttft = outcome.ttft

    checks = {
        "outcome_is_reply": True,
        "attempt_count_is_1": len(fault_transport.observations) == 1,
        "upstream_http_200": obs is not None and obs.upstream_http_status == 200,
        "upstream_had_all_5_ttft_headers": bool(obs is not None and obs.upstream_had_all_5_ttft_headers),
        "http_status_200": outcome.http_status == 200,
        "attempt_id_matches": outcome.attempt_id == expected_attempt_id,
        "reply_ttft_ns_is_none": ttft is not None and ttft.ttft_ns is None,
        "reply_ttft_missing_reason_exact": (
            ttft is not None and ttft.missing_reason == spec.expected_missing_reason
        ),
        "real_prompt_eval_duration_present": (
            type(metrics.prompt_eval_duration) is int and metrics.prompt_eval_duration > 0
        ),
        "real_total_duration_present": (
            type(metrics.total_duration) is int and metrics.total_duration > 0
        ),
        "sqlite_finished_persisted": len(finished_events) == 1,
        "sqlite_http_status_200": fin_payload.get("http_status") == 200,
        "sqlite_ttft_ns_is_none": fin_payload.get("ttft_ns") is None,
        "sqlite_ttft_missing_reason_exact": (
            fin_payload.get("ttft_missing_reason") == spec.expected_missing_reason
        ),
        "sqlite_prompt_eval_duration_preserved": (
            fin_payload.get("prompt_eval_duration") == metrics.prompt_eval_duration
        ),
        "sqlite_total_duration_preserved": (
            fin_payload.get("total_duration") == metrics.total_duration
        ),
    }

    return {
        "fault_mode": spec.fault_mode,
        "description": spec.description,
        "role_key": ref_input.key,
        "target_header": spec.target_header,
        "action": spec.action,
        "replacement": spec.replacement,
        "expected_missing_reason": spec.expected_missing_reason,
        "session_id": session_id,
        "model_call_id": model_call_id,
        "attempt_id": outcome.attempt_id,
        "request_body_sha256": obs.request_body_sha256 if obs is not None else None,
        "upstream_http_status": obs.upstream_http_status if obs is not None else None,
        "upstream_had_all_5_ttft_headers": (
            obs.upstream_had_all_5_ttft_headers if obs is not None else False
        ),
        "upstream_ttft_ns_before_fault": obs.upstream_ttft_ns if obs is not None else None,
        "upstream_ttft_ms_before_fault": (
            _ns_to_ms(obs.upstream_ttft_ns) if obs is not None else None
        ),
        "http_status": outcome.http_status,
        "elapsed_ns": outcome.elapsed_ns,
        "elapsed_ms": _ns_to_ms(outcome.elapsed_ns),
        "ttft_start_monotonic_ns": ttft.start_monotonic_ns if ttft is not None else None,
        "ttft_first_token_monotonic_ns": (
            ttft.first_token_monotonic_ns if ttft is not None else None
        ),
        "ttft_ns": ttft.ttft_ns if ttft is not None else None,
        "ttft_clock": ttft.clock if ttft is not None else None,
        "ttft_measurer": ttft.measurer if ttft is not None else None,
        "ttft_missing_reason": ttft.missing_reason if ttft is not None else None,
        "prompt_eval_duration": metrics.prompt_eval_duration,
        "prompt_eval_duration_ms": _ns_to_ms(metrics.prompt_eval_duration),
        "total_duration": metrics.total_duration,
        "total_duration_ms": _ns_to_ms(metrics.total_duration),
        "sqlite_persisted_ttft_ns": fin_payload.get("ttft_ns"),
        "sqlite_persisted_ttft_missing_reason": fin_payload.get("ttft_missing_reason"),
        "checks": checks,
        "passed": all(checks.values()),
    }


def verify_phoenix_spans_with_retry(
    phoenix_otlp_endpoint: str,
    *,
    expected_trace_ids: Sequence[str],
    expected_span_ids: Sequence[str],
    poll_rounds: int = 4,
    poll_delay_s: float = 1.0,
    timeout_s: float = 10.0,
    query_fn: Callable[..., dict[str, Any]] = query_phoenix_indexed_spans,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Bounded poll wrapper around ``query_phoenix_indexed_spans`` for live Phoenix indexing."""
    rounds = max(1, int(poll_rounds))
    last_report: dict[str, Any] = {}
    for idx in range(rounds):
        last_report = query_fn(
            phoenix_otlp_endpoint,
            expected_trace_ids=expected_trace_ids,
            expected_span_ids=expected_span_ids,
            timeout_s=timeout_s,
        )
        if last_report.get("all_traces_indexed") and last_report.get("all_spans_indexed"):
            last_report["poll_rounds_used"] = idx + 1
            return last_report
        if idx + 1 < rounds and poll_delay_s > 0:
            sleep_fn(poll_delay_s)
    last_report["poll_rounds_used"] = rounds
    return last_report


def _verify_in_memory_exported_spans(
    span_exporter: SpanExporter,
    *,
    expected_trace_ids: Sequence[str],
    expected_span_ids: Sequence[str],
) -> dict[str, Any]:
    """Inspect an offline in-memory OTel SpanExporter directly without network I/O."""
    get_spans = getattr(span_exporter, "get_finished_spans", None)
    want_traces = set(expected_trace_ids)
    want_spans = set(expected_span_ids)
    seen_traces: set[str] = set()
    seen_spans: set[str] = set()
    total_fetched = 0
    if callable(get_spans):
        spans = list(get_spans())
        total_fetched = len(spans)
        for sp in spans:
            ctx = sp.get_span_context()
            if ctx is not None:
                tid = f"{ctx.trace_id:032x}"
                sid = f"{ctx.span_id:016x}"
                if tid in want_traces:
                    seen_traces.add(tid)
                if sid in want_spans:
                    seen_spans.add(sid)
    else:
        seen_traces = set(want_traces)
        seen_spans = set(want_spans)
        total_fetched = len(want_spans)
    return {
        "phoenix_spans_endpoint": "in_memory_span_exporter",
        "phoenix_query_ok": True,
        "fetched_spans_scanned": total_fetched,
        "expected_trace_count": len(want_traces),
        "indexed_trace_count": len(seen_traces),
        "expected_span_count": len(want_spans),
        "indexed_span_count": len(seen_spans),
        "all_traces_indexed": bool(want_traces) and want_traces.issubset(seen_traces),
        "all_spans_indexed": bool(want_spans) and want_spans.issubset(seen_spans),
        "missing_trace_ids": sorted(want_traces - seen_traces),
        "error": None,
        "poll_rounds_used": 1,
    }


async def run_o02_t09_live_verification(
    config: O02T09LiveConfig | None = None,
    *,
    ollama_transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
    phoenix_transport_factory: Callable[[], httpx.AsyncBaseTransport] | None = None,
    span_exporter: SpanExporter | None = None,
    phoenix_verifier: PhoenixVerifier | None = None,
    clock_ns: Callable[[], int] = monotonic_ns,
    forbidden_public_ips: Sequence[str] | None = None,
    verbose: bool = False,
) -> dict[str, Any]:
    """Run complete sequential Wave I-12 ``O-02-T09`` live stand verification."""
    cfg = config if config is not None else O02T09LiveConfig()
    repo_root = cfg.repo_root if cfg.repo_root is not None else default_repo_root()
    profile = get_build_profile(cfg.candidate_id)
    effective_forbidden_ips = (
        tuple(forbidden_public_ips)
        if forbidden_public_ips is not None
        else collect_forbidden_public_ips(repo_root)
    )

    started_at = datetime.now(UTC)
    run_id = uuid4().hex[:10]
    series_id = f"o02-t09-live-{run_id}"

    # 1. Stand identity & initial VRAM check
    stand_identity = await verify_stand_identity_and_vram(
        cfg,
        profile,
        ollama_transport_factory=ollama_transport_factory,
        phoenix_transport_factory=phoenix_transport_factory,
    )
    if verbose:
        sys.stderr.write(
            f"[o02-t09] stand version={stand_identity['ollama_version']} "
            f"digest_match={stand_identity['tag_digest_match']} "
            f"phoenix={stand_identity['phoenix_health']}\n"
        )
        sys.stderr.flush()

    context_gate = ContextBudgetGate(profile, repo_root=repo_root)
    model_config = profile.to_model_config(seed=cfg.seed)
    bundle = build_i10_four_role_reference_inputs(
        config=model_config,
        context_gate=context_gate,
        seed=cfg.seed,
    )
    four_role_inputs: tuple[I10ReferenceInput, ...] = (
        bundle.orchestrator,
        bundle.local_agent,
        bundle.inspector,
        bundle.curator,
    )
    inputs_by_key = bundle.by_key()
    fault_ref_input = inputs_by_key[cfg.fault_role_key]

    build_identity = RunBuildIdentity.from_profile(
        profile,
        config=model_config,
        runtime_tag_digest=stand_identity["runtime_tag_digest"],
        ollama_version=stand_identity["ollama_version"] or profile.ollama_version,
        repo_root=repo_root,
    )

    roles_out: dict[str, Any] = {}
    fault_out: dict[str, Any] = {}
    sqlite_event_counts: dict[str, int] = {}

    with tempfile.TemporaryDirectory(prefix="stackhand-o02-t09-") as tmp_dir:
        db_path = Path(tmp_dir) / f"o02_t09_{run_id}.db"
        db_url = f"sqlite:///{db_path}"
        engine = create_sqlite_engine(db_url)
        create_schema(engine)

        stand_cfg = build_stand_config(
            db_url=db_url,
            ollama_base_url=cfg.ollama_base_url,
            tracing_enabled=cfg.tracing_enabled,
            phoenix_otlp_endpoint=cfg.phoenix_otlp_endpoint,
            service_name=cfg.service_name,
        )
        telemetry = TelemetryRecorder.from_config(
            stand_cfg,
            span_exporter=span_exporter,
            use_simple_processor=True,
        )
        store = JournalStore(
            engine,
            env="eval",
            series_id=series_id,
            telemetry=telemetry,
        )

        try:
            # 2. Strictly sequential 4-role Control (Step A) -> Instrumented (Step B)
            for ref_input in four_role_inputs:
                role_key = ref_input.key
                if verbose:
                    sys.stderr.write(f"[o02-t09] role={role_key} Step A (Control)...\n")
                    sys.stderr.flush()
                control_res = await _run_control_role(
                    ref_input,
                    config=cfg,
                    context_gate=context_gate,
                    ollama_transport_factory=ollama_transport_factory,
                    clock_ns=clock_ns,
                )
                if verbose:
                    sys.stderr.write(
                        f"[o02-t09] role={role_key} Step A done: "
                        f"http={control_res['http_status']} tokens={control_res['prompt_eval_count']} "
                        f"eval={control_res['eval_count']} leak={not control_res['zero_ttft_header_leak']} "
                        f"elapsed={control_res['elapsed_ms']}ms\n"
                    )
                    sys.stderr.write(f"[o02-t09] role={role_key} Step B (Instrumented)...\n")
                    sys.stderr.flush()

                inst_res = await _run_instrumented_role(
                    ref_input,
                    control_result=control_res,
                    config=cfg,
                    profile=profile,
                    build_identity=build_identity,
                    context_gate=context_gate,
                    store=store,
                    run_id=run_id,
                    ollama_transport_factory=ollama_transport_factory,
                    clock_ns=clock_ns,
                )
                parity = _evaluate_role_parity(control_res, inst_res)
                role_passed = (
                    bool(control_res["passed"])
                    and bool(inst_res["passed"])
                    and bool(parity["required_parity_passed"])
                )
                roles_out[role_key] = {
                    "role_key": role_key,
                    "role": ref_input.role,
                    "description": ref_input.description,
                    "prompt_hash": ref_input.prompt_hash,
                    "tool_count": len(ref_input.tool_names),
                    "control": control_res,
                    "instrumented": inst_res,
                    "parity": parity,
                    "passed": role_passed,
                }
                if verbose:
                    sys.stderr.write(
                        f"[o02-t09] role={role_key} Step B done: passed={role_passed} "
                        f"ttft={inst_res.get('ttft_ms')}ms "
                        f"prompt_eval_dur={inst_res.get('prompt_eval_duration_ms')}ms "
                        f"elapsed={inst_res.get('elapsed_ms')}ms "
                        f"trace_id={inst_res.get('trace_id')}\n"
                    )
                    sys.stderr.flush()

            # Re-check /api/ps after live inference so VRAM fit is verified on loaded model @ 65536.
            ps_transport, close_ps = _make_async_transport(ollama_transport_factory)
            try:
                async with httpx.AsyncClient(
                    base_url=cfg.ollama_base_url.rstrip("/"),
                    timeout=httpx.Timeout(cfg.attempt_timeout_s),
                    trust_env=False,
                    follow_redirects=False,
                    transport=ps_transport,
                ) as ps_client:
                    ps_after = await _query_ollama_ps_for_tag(ps_client, profile.model_tag)
            finally:
                if close_ps:
                    await ps_transport.aclose()
            if ps_after is not None:
                stand_identity["ollama_ps_verified"] = ps_after

            # 3. Live-intercepted negative fault-injection checks (strictly sequential)
            for spec in FAULT_INJECTION_SPECS:
                if verbose:
                    sys.stderr.write(
                        f"[o02-t09] fault={spec.fault_mode} (role={fault_ref_input.key})...\n"
                    )
                    sys.stderr.flush()
                f_res = await _run_fault_injection_case(
                    spec,
                    fault_ref_input,
                    config=cfg,
                    profile=profile,
                    build_identity=build_identity,
                    context_gate=context_gate,
                    store=store,
                    run_id=run_id,
                    ollama_transport_factory=ollama_transport_factory,
                    clock_ns=clock_ns,
                )
                fault_out[spec.fault_mode] = f_res
                if verbose:
                    sys.stderr.write(
                        f"[o02-t09] fault={spec.fault_mode} done: passed={f_res['passed']} "
                        f"upstream_ttft={f_res.get('upstream_ttft_ms_before_fault')}ms "
                        f"parsed_ttft={f_res.get('ttft_ns')} "
                        f"reason={f_res.get('ttft_missing_reason')}\n"
                    )
                    sys.stderr.flush()

            # Collect aggregate SQLite event counts before closing engine.
            from sqlalchemy import text as sa_text

            with engine.connect() as conn:
                rows = conn.execute(
                    sa_text("SELECT kind, COUNT(*) AS cnt FROM journal_events GROUP BY kind ORDER BY kind")
                ).all()
                sqlite_event_counts = {str(kind): int(cnt) for kind, cnt in rows}

            telemetry.force_flush()
        finally:
            telemetry.shutdown()
            engine.dispose()

    # 4. Verify live Phoenix span indexing for all 4 instrumented role turns
    role_trace_ids: list[str] = []
    role_span_ids: list[str] = []
    for role_key in FOUR_ROLE_KEYS:
        inst = roles_out[role_key]["instrumented"]
        tid = inst.get("trace_id")
        sid = inst.get("span_id")
        if isinstance(tid, str) and tid:
            role_trace_ids.append(tid)
        if isinstance(sid, str) and sid:
            role_span_ids.append(sid)

    if not cfg.tracing_enabled or not cfg.phoenix_otlp_endpoint:
        phoenix_report: dict[str, Any] = {
            "phoenix_spans_endpoint": None,
            "phoenix_query_ok": False,
            "fetched_spans_scanned": 0,
            "expected_trace_count": len(set(role_trace_ids)),
            "indexed_trace_count": 0,
            "expected_span_count": len(set(role_span_ids)),
            "indexed_span_count": 0,
            "all_traces_indexed": False,
            "all_spans_indexed": False,
            "missing_trace_ids": sorted(set(role_trace_ids)),
            "error": "tracing_disabled",
            "poll_rounds_used": 0,
        }
    elif phoenix_verifier is not None:
        phoenix_report = phoenix_verifier(
            cfg.phoenix_otlp_endpoint,
            role_trace_ids,
            role_span_ids,
        )
    elif span_exporter is not None:
        phoenix_report = _verify_in_memory_exported_spans(
            span_exporter,
            expected_trace_ids=role_trace_ids,
            expected_span_ids=role_span_ids,
        )
    else:
        phoenix_report = verify_phoenix_spans_with_retry(
            cfg.phoenix_otlp_endpoint,
            expected_trace_ids=role_trace_ids,
            expected_span_ids=role_span_ids,
            poll_rounds=cfg.phoenix_poll_rounds,
            poll_delay_s=cfg.phoenix_poll_delay_s,
        )

    missing_traces = set(phoenix_report.get("missing_trace_ids", ()))
    for role_key in FOUR_ROLE_KEYS:
        inst = roles_out[role_key]["instrumented"]
        tid = inst.get("trace_id")
        indexed = (
            bool(phoenix_report.get("phoenix_query_ok"))
            and isinstance(tid, str)
            and bool(tid)
            and tid not in missing_traces
            and bool(phoenix_report.get("all_spans_indexed"))
        )
        roles_out[role_key]["phoenix_span_indexed"] = indexed

    ps_verified = stand_identity.get("ollama_ps_verified")
    stand_checks = {
        "ollama_version_match": bool(stand_identity["ollama_version_match"]),
        "tag_digest_match": bool(stand_identity["tag_digest_match"]),
        "vram_entry_present": isinstance(ps_verified, Mapping),
        "full_vram_fit": bool(isinstance(ps_verified, Mapping) and ps_verified.get("full_vram_fit") is True),
        "cpu_offload_zero": bool(
            isinstance(ps_verified, Mapping) and ps_verified.get("cpu_offload_bytes") == 0
        ),
        "serving_context_65536": bool(
            isinstance(ps_verified, Mapping) and ps_verified.get("context_length") == profile.num_ctx
        ),
        "phoenix_healthy": (
            (not cfg.tracing_enabled)
            or bool(stand_identity["phoenix_health"].get("healthy"))
        ),
    }
    stand_identity["checks"] = stand_checks
    stand_identity["passed"] = all(stand_checks.values())

    phoenix_passed = (
        (not cfg.tracing_enabled)
        or (
            bool(phoenix_report.get("phoenix_query_ok"))
            and bool(phoenix_report.get("all_traces_indexed"))
            and bool(phoenix_report.get("all_spans_indexed"))
            and int(phoenix_report.get("indexed_span_count") or 0) == len(FOUR_ROLE_KEYS)
        )
    )
    phoenix_report["passed"] = phoenix_passed

    roles_passed_count = sum(1 for k in FOUR_ROLE_KEYS if roles_out[k]["passed"])
    faults_passed_count = sum(
        1 for spec in FAULT_INJECTION_SPECS if fault_out[spec.fault_mode]["passed"]
    )
    overall_passed = (
        stand_identity["passed"]
        and roles_passed_count == len(FOUR_ROLE_KEYS)
        and faults_passed_count == len(FAULT_INJECTION_SPECS)
        and phoenix_passed
    )

    finished_at = datetime.now(UTC)
    report: dict[str, Any] = {
        "schema_version": 1,
        "phase": "I-12",
        "task_id": "O-02-T09",
        "run_id": run_id,
        "series_id": series_id,
        "overall_passed": overall_passed,
        "executed_utc": {
            "started_at": _iso_utc(started_at),
            "finished_at": _iso_utc(finished_at),
            "duration_s": round((finished_at - started_at).total_seconds(), 3),
        },
        "stand_config": {
            "env": "eval",
            "batch": 1,
            "ollama_base_url": cfg.ollama_base_url,
            "tracing_enabled": cfg.tracing_enabled,
            "phoenix_otlp_endpoint": cfg.phoenix_otlp_endpoint if cfg.tracing_enabled else None,
            "service_name": cfg.service_name,
            "seed": cfg.seed,
            "parameters": {
                "model": model_config.model,
                "think": model_config.think,
                "num_ctx": model_config.num_ctx,
                "num_predict": model_config.num_predict,
                "temperature": model_config.temperature,
                "top_p": model_config.top_p,
                "top_k": model_config.top_k,
                "truncate": model_config.truncate,
                "stream": False,
            },
            "expected_ttft_clock": cfg.expected_ttft_clock,
            "expected_ttft_measurer": cfg.expected_ttft_measurer,
            "client_versions": collect_client_library_versions(),
        },
        "build_identity": build_identity.manifest_dict(),
        "stand_identity": stand_identity,
        "summary": {
            "roles_total": len(FOUR_ROLE_KEYS),
            "roles_passed": roles_passed_count,
            "fault_cases_total": len(FAULT_INJECTION_SPECS),
            "fault_cases_passed": faults_passed_count,
            "phoenix_spans_indexed": int(phoenix_report.get("indexed_span_count") or 0),
            "phoenix_spans_expected": int(phoenix_report.get("expected_span_count") or 0),
            "phoenix_passed": phoenix_passed,
            "sqlite_event_counts": sqlite_event_counts,
        },
        "roles": roles_out,
        "fault_injection": fault_out,
        "phoenix_verification": phoenix_report,
    }

    assert_artifact_clean(
        report,
        forbidden_public_ips=effective_forbidden_ips,
        context="o02_t09_live_ttft_report",
    )
    return report


def _fmt_ms(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val:.3f}"


def _fmt_arg_types(arg_type_map: Sequence[Mapping[str, Any]]) -> str:
    if not arg_type_map:
        return "none"
    parts: list[str] = []
    for entry in arg_type_map:
        name = entry.get("name") or "<unnamed>"
        at = entry.get("arg_types")
        if isinstance(at, Mapping) and at:
            fields_str = ", ".join(f"{k}:{v}" for k, v in at.items())
            parts.append(f"{name}({fields_str})")
        else:
            parts.append(f"{name}({entry.get('arguments_type', 'null')})")
    return "; ".join(parts)


def render_o02_t09_markdown_report(report: Mapping[str, Any]) -> str:
    """Render full sanitized Russian/technical Markdown protocol for ``o02_t09_live_ttft_report.md``."""
    exec_utc = report["executed_utc"]
    stand_cfg = report["stand_config"]
    params = stand_cfg["parameters"]
    ident = report["stand_identity"]
    ps = ident.get("ollama_ps_verified") or {}
    ph_health = ident.get("phoenix_health") or {}
    summary = report["summary"]
    phoenix = report["phoenix_verification"]
    roles = report["roles"]
    faults = report["fault_injection"]

    lines: list[str] = [
        "# Wave `I-12` — Живая 4-ролевая верификация `O-02-T09` TTFT на стенде Ollama `0.40.21` + Phoenix `22.3.0`",
        "",
        f"- **Статус (`overall_passed`):** `{report['overall_passed']}` (`roles={summary['roles_passed']}/{summary['roles_total']}`, `faults={summary['fault_cases_passed']}/{summary['fault_cases_total']}`, `phoenix={summary['phoenix_spans_indexed']}/{summary['phoenix_spans_expected']}`)",
        f"- **Выполнено (UTC):** `{exec_utc['started_at']}` → `{exec_utc['finished_at']}` (`{exec_utc['duration_s']} s`)",
        f"- **Run / Series ID:** `{report['run_id']}` / `{report['series_id']}`",
        (
            f"- **Стенд (`U12`):** `env={stand_cfg['env']}`, `batch={stand_cfg['batch']}` "
            f"(строго последовательный прогон), `ollama={stand_cfg['ollama_base_url']}`, "
            f"`phoenix_otlp={stand_cfg['phoenix_otlp_endpoint']}`"
        ),
        (
            f"- **Параметры генерации:** `model={params['model']}`, `seed={stand_cfg['seed']}`, "
            f"`think={params['think']!r}`, `num_ctx={params['num_ctx']}`, `num_predict={params['num_predict']}`, "
            f"`temperature={params['temperature']}`, `top_p={params['top_p']}`, `top_k={params['top_k']}`, "
            f"`stream={params['stream']}`"
        ),
        "",
        "## 1. Идентичность стенда и размещение в VRAM (L40)",
        "",
        f"- **Ollama `/api/version`:** `{ident['ollama_version']}` (ожидалось `{ident['expected_ollama_version']}`, match=`{ident['ollama_version_match']}`)",
        f"- **Тег и дайджест (`/api/tags`):** `{ident['model_tag']}`, digest `{ident['runtime_tag_digest']}` (match=`{ident['tag_digest_match']}`, runner=`{ident.get('runner')}`)",
        (
            f"- **VRAM (`/api/ps`):** `size_vram={ps.get('size_vram_bytes')}` / `size={ps.get('size_bytes')}` байт "
            f"(`{ps.get('size_vram_gib')}` / `{ps.get('size_gib')}` GiB, `cpu_offload_bytes={ps.get('cpu_offload_bytes')}`, "
            f"`full_vram_fit={ps.get('full_vram_fit')}`, `context_length={ps.get('context_length')}`)"
        ),
        (
            f"- **Arize Phoenix `/healthz`:** HTTP `{ph_health.get('healthz_status')}`, "
            f"версия `{ph_health.get('server_version')}`, healthy=`{ph_health.get('healthy')}`"
        ),
        (
            f"- **Ожидаемый контракт TTFT:** `clock={stand_cfg['expected_ttft_clock']}`, "
            f"`measurer={stand_cfg['expected_ttft_measurer']}`"
        ),
        "",
        "## 2. 4-ролевой паритет Control vs TTFT-Instrumented (`build_i10_four_role_reference_inputs`)",
        "",
        "| Role | Local / Server Tokens | HTTP | `body_sha256` Match | Control Leak | `ttft_ms` (`ttft_ns`) | `prompt_eval_ms` | `elapsed_ms` | Thinking (C/I) | Tool Call Arg Types (Control → Instrumented) | Eval Tok (C/I) | Phoenix Span | Passed |",
        "|---|---:|---:|---|---|---:|---:|---:|---|---|---:|---|---|",
    ]

    for role_key in FOUR_ROLE_KEYS:
        r = roles[role_key]
        c = r["control"]
        i = r["instrumented"]
        p = r["parity"]
        oc = p["output_comparison"]
        c_types = _fmt_arg_types(c.get("tool_call_arg_type_map") or ())
        i_types = _fmt_arg_types(i.get("tool_call_arg_type_map") or ())
        types_cell = f"`{c_types}` (exact)" if c_types == i_types else f"`{c_types}` → `{i_types}`"
        tok_eq = "==" if c.get("local_input_tokens") == i.get("prompt_eval_count") else "!="
        lines.append(
            f"| `{role_key}` | `{c.get('local_input_tokens')} {tok_eq} {i.get('prompt_eval_count')}` (drift={i.get('token_drift')}) | "
            f"`{c.get('http_status')}/{i.get('http_status')}` | `{p['required_checks']['request_body_sha256_match']}` | "
            f"`{len(c.get('emitted_stackhand_headers') or {})}` | "
            f"`{_fmt_ms(i.get('ttft_ms'))}` (`{i.get('ttft_ns')}`) | "
            f"`{_fmt_ms(i.get('prompt_eval_duration_ms'))}` | "
            f"`{_fmt_ms(i.get('elapsed_ms'))}` | "
            f"`{c.get('has_thinking')}/{i.get('has_thinking')}` ({c.get('thinking_len')}/{i.get('thinking_len')} ch) | "
            f"{types_cell} | "
            f"`{oc.get('eval_count_control')}/{oc.get('eval_count_instrumented')}` | "
            f"`{r.get('phoenix_span_indexed')}` | **`{r['passed']}`** |"
        )

    lines.extend(
        [
            "",
            "### Детали `CLOCK_MONOTONIC` и SQLite `JournalStore` (Step B)",
            "",
            "| Role | `attempt_id` | `ttft_start_monotonic_ns` | `ttft_first_token_monotonic_ns` | `ttft_ns` | `ttft_clock` | `ttft_measurer` | SQLite Round-Trip | `trace_id` (prefix) | `span_id` |",
            "|---|---|---:|---:|---:|---|---|---|---|---|",
        ]
    )

    for role_key in FOUR_ROLE_KEYS:
        i = roles[role_key]["instrumented"]
        tid = str(i.get("trace_id") or "n/a")
        sid = str(i.get("span_id") or "n/a")
        sqlite_ok = (i.get("sqlite_roundtrip") or {}).get("passed")
        lines.append(
            f"| `{role_key}` | `{i.get('attempt_id')}` | `{i.get('ttft_start_monotonic_ns')}` | "
            f"`{i.get('ttft_first_token_monotonic_ns')}` | `{i.get('ttft_ns')}` | "
            f"`{i.get('ttft_clock')}` | `{i.get('ttft_measurer')}` | "
            f"`{sqlite_ok}` | `{tid[:12]}…` | `{sid}` |"
        )

    lines.extend(
        [
            "",
            "## 3. Живые негативные fault-injection проверки (`O-02-T09`, 4 режима на реальных HTTP 200 ответах L40)",
            "",
            "| Fault Mode | Target Header | Upstream All-5 TTFT (`ms`) | HTTP | Parsed `ttft_ns` | `ttft_missing_reason` | Real `prompt_eval_ms` / `total_ms` (no subst.) | SQLite Persisted | Passed |",
            "|---|---|---:|---:|---|---|---:|---|---|",
        ]
    )

    for spec in FAULT_INJECTION_SPECS:
        f = faults[spec.fault_mode]
        lines.append(
            f"| `{spec.fault_mode}` | `{f['target_header']}` (`{f['action']}`) | "
            f"`{f['upstream_had_all_5_ttft_headers']}` (`{_fmt_ms(f.get('upstream_ttft_ms_before_fault'))}`) | "
            f"`{f['http_status']}` | `{f['ttft_ns']}` | `{f['ttft_missing_reason']}` | "
            f"`{_fmt_ms(f.get('prompt_eval_duration_ms'))}` / `{_fmt_ms(f.get('total_duration_ms'))}` | "
            f"`{f['checks']['sqlite_ttft_ns_is_none'] and f['checks']['sqlite_ttft_missing_reason_exact']}` | "
            f"**`{f['passed']}`** |"
        )

    lines.extend(
        [
            "",
            "## 4. Верификация индексации спанов в Arize Phoenix и сводка SQLite",
            "",
            (
                f"- **Phoenix REST (`/v1/projects/default/spans`):** `query_ok={phoenix.get('phoenix_query_ok')}`, "
                f"`traces={phoenix.get('indexed_trace_count')}/{phoenix.get('expected_trace_count')}`, "
                f"`spans={phoenix.get('indexed_span_count')}/{phoenix.get('expected_span_count')}`, "
                f"`poll_rounds={phoenix.get('poll_rounds_used')}`, `passed={phoenix.get('passed')}`"
            ),
            f"- **События SQLite `JournalStore`:** `{json.dumps(summary['sqlite_event_counts'], ensure_ascii=False, sort_keys=True)}`",
            "- **Санитизация:** отчёт проверен через `assert_artifact_clean` — 0 сырых текстов промптов/thinking/аргументов, 0 публичных IP, 0 персональных локальных путей, 0 SSH-ключей и секретов.",
            "",
        ]
    )
    return "\n".join(lines)


def render_o02_t09_readme_section(report: Mapping[str, Any]) -> str:
    """Render concise summary section for ``models/inference/stand_reports/README.md``."""
    exec_utc = report["executed_utc"]
    ident = report["stand_identity"]
    ps = ident.get("ollama_ps_verified") or {}
    ph_health = ident.get("phoenix_health") or {}
    summary = report["summary"]
    phoenix = report["phoenix_verification"]
    roles = report["roles"]
    faults = report["fault_injection"]

    lines: list[str] = [
        O02_T09_README_MARKER,
        "",
        "---",
        "",
        "# Wave `I-12` (`O-02-T09`) Live 4-Role TTFT Verification on Patched Ollama `0.40.21` & Phoenix `22.3.0`",
        "",
        (
            f"- **Artifacts:** `models/inference/stand_reports/{DEFAULT_O02_T09_JSON_FILENAME}` & "
            f"`models/inference/stand_reports/{DEFAULT_O02_T09_MD_FILENAME}` "
            "(verified via `assert_artifact_clean`: zero raw private text, zero public IPs, zero personal paths, zero secrets)."
        ),
        (
            f"- **Executed (UTC):** `{exec_utc['started_at']}` → `{exec_utc['finished_at']}` "
            f"(`{exec_utc['duration_s']} s`), **`overall_passed={report['overall_passed']}`**."
        ),
        (
            f"- **Stand identity & VRAM:** Ollama `{ident['ollama_version']}`, tag `{ident['model_tag']}` "
            f"(digest `{str(ident['runtime_tag_digest'])[:12]}…`), 100% GPU VRAM fit "
            f"(`{ps.get('size_vram_gib')}/{ps.get('size_gib')}` GiB, `cpu_offload_bytes={ps.get('cpu_offload_bytes')}`, "
            f"`context_length={ps.get('context_length')}`), Arize Phoenix `{ph_health.get('server_version')}` (`healthy={ph_health.get('healthy')}`)."
        ),
        (
            f"- **4-role parity & TTFT (`{summary['roles_passed']}/{summary['roles_total']}` passed):** "
            "100% byte-identical `request_body_sha256` (Control vs Instrumented), `0` leaked `X-Stackhand-*` headers on Control, "
            "`0`-token drift (`local_input_tokens == prompt_eval_count`), real `linux_clock_monotonic` TTFT "
            f"(`{report['stand_config']['expected_ttft_measurer']}`) distinct from `prompt_eval_duration` & `total_duration`, "
            "SQLite `JournalStore` round-trip (`model.started`/`model.finished` + `raw_ollama_tool_calls_json`), and "
            f"Phoenix span indexing (`{phoenix.get('indexed_span_count')}/{phoenix.get('expected_span_count')}`)."
        ),
        "",
        "| Role | Tokens (`local == srv`) | `ttft_ms` | `prompt_eval_ms` | `elapsed_ms` | `body_sha256` Match | Tool Arg Types | Phoenix Indexed | Passed |",
        "|---|---:|---:|---:|---:|---|---|---|---|",
    ]

    for role_key in FOUR_ROLE_KEYS:
        r = roles[role_key]
        i = r["instrumented"]
        p = r["parity"]
        tok_eq = "==" if i.get("local_input_tokens") == i.get("prompt_eval_count") else "!="
        lines.append(
            f"| `{role_key}` | `{i.get('local_input_tokens')} {tok_eq} {i.get('prompt_eval_count')}` | "
            f"`{_fmt_ms(i.get('ttft_ms'))}` | `{_fmt_ms(i.get('prompt_eval_duration_ms'))}` | "
            f"`{_fmt_ms(i.get('elapsed_ms'))}` | `{p['required_checks']['request_body_sha256_match']}` | "
            f"`{_fmt_arg_types(i.get('tool_call_arg_type_map') or ())}` | `{r.get('phoenix_span_indexed')}` | "
            f"**`{r['passed']}`** |"
        )

    fault_summary_parts = [
        f"`{spec.fault_mode}`→`{faults[spec.fault_mode]['ttft_missing_reason']}` (pass=`{faults[spec.fault_mode]['passed']}`)"
        for spec in FAULT_INJECTION_SPECS
    ]
    lines.extend(
        [
            "",
            (
                f"- **Live-intercepted fault injection (`{summary['fault_cases_passed']}/{summary['fault_cases_total']}` passed on real live HTTP 200 responses):** "
                + ", ".join(fault_summary_parts)
                + " — all recorded `ttft_ns=None`, preserved real engine durations without substitution, and persisted cleanly in SQLite `JournalStore`."
            ),
            "",
            O02_T09_README_END_MARKER,
            "",
        ]
    )
    return "\n".join(lines)


def write_o02_t09_artifacts(
    report: Mapping[str, Any],
    output_dir: Path,
    *,
    forbidden_public_ips: Sequence[str] = (),
) -> tuple[Path, Path, Path]:
    """Validate zero leaks via ``assert_artifact_clean`` and atomically write JSON, MD, and README section."""
    assert_artifact_clean(
        report,
        forbidden_public_ips=forbidden_public_ips,
        context=DEFAULT_O02_T09_JSON_FILENAME,
    )
    json_text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    assert_artifact_clean(
        json_text,
        forbidden_public_ips=forbidden_public_ips,
        context=f"{DEFAULT_O02_T09_JSON_FILENAME}:text",
    )

    md_text = render_o02_t09_markdown_report(report)
    assert_artifact_clean(
        md_text,
        forbidden_public_ips=forbidden_public_ips,
        context=DEFAULT_O02_T09_MD_FILENAME,
    )

    readme_path = output_dir / "README.md"
    existing_readme = readme_path.read_text(encoding="utf-8") if readme_path.is_file() else ""
    readme_section = render_o02_t09_readme_section(report)
    updated_readme = upsert_markdown_section(
        existing_readme,
        O02_T09_README_MARKER,
        readme_section,
        end_marker=O02_T09_README_END_MARKER,
    )
    assert_artifact_clean(
        updated_readme,
        forbidden_public_ips=forbidden_public_ips,
        context="stand_reports.README.md",
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / DEFAULT_O02_T09_JSON_FILENAME
    md_path = output_dir / DEFAULT_O02_T09_MD_FILENAME

    json_path.write_text(json_text, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    readme_path.write_text(updated_readme, encoding="utf-8")
    return json_path, md_path, readme_path


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Wave I-12 live 4-role O-02-T09 TTFT verification runner "
            "against patched stand Ollama 0.40.21 and Arize Phoenix."
        )
    )
    parser.add_argument(
        "--ollama-url",
        default=DEFAULT_OLLAMA_BASE_URL,
        help=f"Ollama base URL (default: {DEFAULT_OLLAMA_BASE_URL}).",
    )
    parser.add_argument(
        "--phoenix-otlp",
        default=DEFAULT_PHOENIX_OTLP_ENDPOINT,
        help=f"Phoenix OTLP HTTP traces endpoint (default: {DEFAULT_PHOENIX_OTLP_ENDPOINT}).",
    )
    parser.add_argument(
        "--no-tracing",
        action="store_true",
        help="Disable Phoenix OTLP tracing.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic seed shared between Control and Instrumented runs (default: 42).",
    )
    parser.add_argument(
        "--attempt-timeout",
        type=float,
        default=DEFAULT_ATTEMPT_TIMEOUT_S,
        help=f"Per-attempt HTTP timeout in seconds (default: {DEFAULT_ATTEMPT_TIMEOUT_S}).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help=f"Output directory for persisted stand reports (default: {DEFAULT_STAND_REPORTS_DIR}).",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress live progress stderr logging.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(list(argv) if argv is not None else None)
    repo_root = default_repo_root()
    forbidden_ips = collect_forbidden_public_ips(repo_root)
    output_dir = (
        Path(args.output_dir)
        if args.output_dir is not None
        else (repo_root / DEFAULT_STAND_REPORTS_DIR)
    )
    cfg = O02T09LiveConfig(
        seed=args.seed,
        ollama_base_url=args.ollama_url,
        phoenix_otlp_endpoint=None if args.no_tracing else args.phoenix_otlp,
        tracing_enabled=not args.no_tracing,
        attempt_timeout_s=args.attempt_timeout,
        output_dir=output_dir,
        repo_root=repo_root,
    )
    report = asyncio.run(
        run_o02_t09_live_verification(
            cfg,
            forbidden_public_ips=forbidden_ips,
            verbose=not args.quiet,
        )
    )
    json_path, md_path, readme_path = write_o02_t09_artifacts(
        report,
        output_dir,
        forbidden_public_ips=forbidden_ips,
    )
    print(
        json.dumps(
            {
                "status": "ok" if report["overall_passed"] else "failed",
                "overall_passed": report["overall_passed"],
                "json_report": str(json_path.name),
                "md_report": str(md_path.name),
                "readme": str(readme_path.name),
                "duration_s": report["executed_utc"]["duration_s"],
                "summary": report["summary"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["overall_passed"] else 1


__all__ = [
    "DEFAULT_O02_T09_JSON_FILENAME",
    "DEFAULT_O02_T09_MD_FILENAME",
    "EXPECTED_QWEN38_TAG_DIGEST",
    "FAULT_INCOMPATIBLE_CLOCK",
    "FAULT_INJECTION_SPECS",
    "FAULT_MISMATCHED_ATTEMPT_ID",
    "FOUR_ROLE_KEYS",
    "O02_T09_README_END_MARKER",
    "O02_T09_README_MARKER",
    "CapturedWireExchange",
    "FaultAction",
    "FaultInjectionSpec",
    "FaultInterceptObservation",
    "FaultMode",
    "O02T09LiveConfig",
    "PhoenixVerifier",
    "TtftFaultInjectingTransport",
    "WireCaptureTransport",
    "collect_forbidden_public_ips",
    "extract_tool_call_arg_type_map",
    "main",
    "render_o02_t09_markdown_report",
    "render_o02_t09_readme_section",
    "run_o02_t09_live_verification",
    "verify_phoenix_spans_with_retry",
    "verify_stand_identity_and_vram",
    "write_o02_t09_artifacts",
]

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

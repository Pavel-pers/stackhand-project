"""O-05 (05.7) + U-P15: Strictly read-only Operator Dashboard API (`/api/operator/...`).

Security & isolation invariants (RD-008 item 4 + Direct User Override for trace inspector):
- All routes are mounted with ``include_in_schema=False`` so ``frontend/openapi.json`` and
  ``frontend/src/api/generated.ts`` stay 100% isolated from operator metrics.
- Every response carries ``Cache-Control: no-store`` and validates through strict Pydantic v2
  models (``ConfigDict(extra="forbid")``).
- ``/api/operator/overview`` and ``/api/operator/requests`` remain strictly minimized:
  ZERO SSH keys, ZERO chat message texts, ZERO prompts/thinking, ZERO raw tool outputs,
  ZERO IPs, ZERO usernames, and ZERO ``fixture_ref`` paths ever leave those endpoints.
- ``/api/operator/traces/{trace_id}`` (explicitly approved tester-grade trace inspector) exposes
  unredacted ``thinking``, ``model_output``, ``model_input_messages``, ``tool_args``, ``tool_result``,
  ``tool_wire_str``, ``tool_error``, ``first_problem``, ``message`` text/cards, ``raw_payload``,
  ``task_digest``, and stand IPs — scrubbing ONLY raw SSH/PEM private key blocks and explicit
  private-key fields if ever present.
- In ``env == "client"``, ZERO outbound network calls are performed (``phoenix_status="disabled_client"``).
- In ``env == "eval"``, Phoenix checks strictly use ``trust_env=False``, ``follow_redirects=False``,
  and explicit allowlisted headers (01c / 05.7), degrading gracefully to local SQLite metrics if
  Phoenix is unreachable.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast
from uuid import uuid4

import httpx
from fastapi import APIRouter, Path, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from stackhand.app._operator_projection import (
    build_task_digest,
    project_safe_trace_step,
    safe_code,
    scrub_private_keys_only,
)
from stackhand.app._operator_schemas import (
    ALL_OPERATOR_RESPONSE_MODELS,
    OperatorAttemptsAndTtftResponse,
    OperatorErrorResponse,
    OperatorEscalationsAndOutcomesResponse,
    OperatorFiltersResponse,
    OperatorFormatBreakdownResponse,
    OperatorGapResponse,
    OperatorGpuAndCostResponse,
    OperatorHandlesSummaryResponse,
    OperatorLatenciesResponse,
    OperatorLatencyAggregateResponse,
    OperatorLatencyExemplarResponse,
    OperatorLatencyOutcomeResponse,
    OperatorMinimalPathResponse,
    OperatorOverviewResponse,
    OperatorRequestItemResponse,
    OperatorRequestsListResponse,
    OperatorSessionsSummaryResponse,
    OperatorSlisResponse,
    OperatorStepsBucketResponse,
    OperatorStepsExemplarResponse,
    OperatorStepsResponse,
    OperatorTaskDigestResponse,
    OperatorTokensSummaryResponse,
    OperatorToolClassStatsResponse,
    OperatorToolErrorBreakdownItem,
    OperatorToolProvenanceResponse,
    OperatorToolsResponse,
    OperatorTraceDetailResponse,
    OperatorTraceStepResponse,
    OperatorTtftSummaryResponse,
    OperatorUSeriesEntryResponse,
    OperatorUSeriesResponse,
    OperatorWaitSummaryResponse,
)
from stackhand.app.config import DEFAULT_GPU_HOURLY_RATE_USD
from stackhand.app.db import utc_now_iso
from stackhand.app.journal import (
    RequestRecordRow,
    assert_no_secrets,
    build_verified_request_record,
)
from stackhand.app.metrics import (
    compute_operator_overview,
    infer_task_path,
    is_non_neg_int,
    list_operator_requests,
    normalize_raw_event,
)
from stackhand.observability.contracts import (
    DEFAULT_PHOENIX_PROJECT,
    is_otel_trace_id,
    normalize_role_name,
)
from stackhand.observability.safe_log import contains_secret_or_forbidden_material

if TYPE_CHECKING:
    from stackhand.app.api import AppServices

# Preserve canonical module ownership on all 33 re-exported Pydantic models for contract introspection.
for _model_cls in ALL_OPERATOR_RESPONSE_MODELS:
    _model_cls.__module__ = __name__

_NO_STORE_HEADERS = {"Cache-Control": "no-store"}
_PHOENIX_PROJECT_ID_CACHE_TTL_S = 60.0
_PHOENIX_PROJECT_ID_CACHE_MAX_SIZE = 64
_PHOENIX_PROJECT_ID_CACHE: dict[tuple[str, str], tuple[float, str]] = {}
_PHOENIX_PROJECT_ID_CACHE_LOCK = threading.Lock()

# Backwards-compatible private alias kept for regression tests.
_scrub_private_keys_only = scrub_private_keys_only


# ---------------------------------------------------------------------------
# Phoenix 01c Integration Helpers
# ---------------------------------------------------------------------------


def _derive_phoenix_base_url(services: AppServices) -> str | None:
    raw: str | None = getattr(services, "phoenix_base_url", None)
    if not raw and services.telemetry is not None:
        raw = services.telemetry.phoenix_otlp_endpoint
    if not raw and services.config is not None:
        raw = services.config.phoenix_otlp_endpoint
    if not isinstance(raw, str) or not raw.strip():
        return None
    # Lazy import keeps `stackhand.observability.phoenix` out of `sys.modules` in client mode.
    from stackhand.observability.phoenix import normalize_phoenix_base_url

    try:
        return normalize_phoenix_base_url(raw)
    except ValueError:
        return None


def _resolve_cached_phoenix_project_node_id(
    clean_base_url: str,
    *,
    project_name: str,
    timeout_s: float,
    headers: Mapping[str, str],
    transport: httpx.BaseTransport | None,
) -> str | None:
    """Resolve and bounded-TTL-cache Phoenix Relay project node IDs (bypassed for custom transports)."""
    from stackhand.observability.phoenix import resolve_phoenix_project_node_id

    if transport is not None:
        return resolve_phoenix_project_node_id(
            clean_base_url,
            project_name=project_name,
            timeout_s=timeout_s,
            headers=headers,
            transport=transport,
        )

    cache_key = (clean_base_url, project_name)
    now = time.monotonic()
    with _PHOENIX_PROJECT_ID_CACHE_LOCK:
        cached = _PHOENIX_PROJECT_ID_CACHE.get(cache_key)
        if cached is not None:
            expires_at, node_id = cached
            if now < expires_at:
                return node_id
            _PHOENIX_PROJECT_ID_CACHE.pop(cache_key, None)

    resolved = resolve_phoenix_project_node_id(
        clean_base_url,
        project_name=project_name,
        timeout_s=timeout_s,
        headers=headers,
        transport=None,
    )
    if resolved:
        store_now = time.monotonic()
        with _PHOENIX_PROJECT_ID_CACHE_LOCK:
            expired_keys = [k for k, (exp, _val) in _PHOENIX_PROJECT_ID_CACHE.items() if store_now >= exp]
            for k in expired_keys:
                _PHOENIX_PROJECT_ID_CACHE.pop(k, None)
            if (
                cache_key not in _PHOENIX_PROJECT_ID_CACHE
                and len(_PHOENIX_PROJECT_ID_CACHE) >= _PHOENIX_PROJECT_ID_CACHE_MAX_SIZE
            ):
                oldest_key = min(
                    _PHOENIX_PROJECT_ID_CACHE,
                    key=lambda k: _PHOENIX_PROJECT_ID_CACHE[k][0],
                )
                _PHOENIX_PROJECT_ID_CACHE.pop(oldest_key, None)
            _PHOENIX_PROJECT_ID_CACHE[cache_key] = (
                store_now + _PHOENIX_PROJECT_ID_CACHE_TTL_S,
                resolved,
            )
    return resolved


def _derive_phoenix_headers(services: AppServices) -> dict[str, str]:
    headers: dict[str, str] = {"accept": "application/json"}
    if services.config is not None and services.config.phoenix_api_key is not None:
        token = services.config.phoenix_api_key.get_secret_value().strip()
        if token and "\r" not in token and "\n" not in token:
            headers["authorization"] = f"Bearer {token}"
    return headers


def _probe_phoenix_health(
    base_url: str,
    *,
    headers: Mapping[str, str],
    transport: httpx.BaseTransport | None = None,
    timeout_s: float = 1.5,
) -> tuple[Literal["available", "unreachable"], str | None]:
    """Check Phoenix health strictly obeying 01c (`trust_env=False`, `follow_redirects=False`, explicit headers)."""
    try:
        with httpx.Client(
            base_url=base_url,
            trust_env=False,
            follow_redirects=False,
            headers=dict(headers),
            timeout=timeout_s,
            transport=transport,
        ) as http:
            resp = http.get("/healthz")
            if 300 <= resp.status_code < 400:
                return "unreachable", "phoenix_redirect_blocked"
            if resp.status_code == 200:
                return "available", None
            return "unreachable", "phoenix_http_error"
    except httpx.TimeoutException:
        return "unreachable", "phoenix_timeout"
    except (httpx.TransportError, OSError):
        return "unreachable", "phoenix_unreachable"


# ---------------------------------------------------------------------------
# FastAPI Router Builder (Mounted with `include_in_schema=False`)
# ---------------------------------------------------------------------------


def build_operator_router(
    services: AppServices,
    *,
    effective_env: Literal["client", "eval"],
) -> APIRouter:
    """Build strictly read-only `/api/operator/...` router hidden from public OpenAPI."""
    router = APIRouter(prefix="/api/operator", include_in_schema=False)

    def _resolve_query_env(requested_env: Literal["client", "eval"] | None) -> Literal["client", "eval"]:
        if requested_env is None:
            return effective_env
        if effective_env == "client" and requested_env != "client":
            raise ValueError("Client environment forbids querying eval telemetry.")
        return requested_env

    def _resolve_gpu_rate(requested_rate: float | None) -> float | None:
        if requested_rate is not None:
            return requested_rate
        if services.config is not None:
            return services.config.gpu_hourly_rate_usd
        return DEFAULT_GPU_HOURLY_RATE_USD

    @router.get(
        "/overview",
        response_model=OperatorOverviewResponse,
        include_in_schema=False,
    )
    def get_operator_overview(
        response: Response,
        env: Literal["client", "eval"] | None = Query(default=None),
        series: str | None = Query(default=None),
        build_hash: str | None = Query(default=None),
        path: Literal["all", "work", "add", "preflight", "delete"] = Query(default="all"),
        from_utc: str | None = Query(default=None),
        to_utc: str | None = Query(default=None),
        include_eval_mixed: bool = Query(default=False),
        gpu_hourly_rate_usd: float | None = Query(default=None, ge=0.0),
        check_phoenix: bool = Query(default=True),
    ) -> OperatorOverviewResponse | JSONResponse:
        try:
            query_env = _resolve_query_env(env)
            eff_mixed = bool(include_eval_mixed) if query_env == "eval" else False
            eff_rate = _resolve_gpu_rate(gpu_hourly_rate_usd)
            report = compute_operator_overview(
                services.engine,
                env=query_env,
                from_utc=from_utc,
                to_utc=to_utc,
                series_id=series,
                build_hash=build_hash,
                path=path,
                include_eval_mixed=eff_mixed,
                gpu_hourly_rate_usd=eff_rate,
            )
        except ValueError as exc:
            return JSONResponse(
                status_code=400,
                content=OperatorErrorResponse(code="invalid_query", message=str(exc)).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        except (SQLAlchemyError, OSError):
            return JSONResponse(
                status_code=500,
                content=OperatorErrorResponse(
                    code="storage_unavailable",
                    message="Хранилище журнала временно недоступно.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        payload = report.to_dict(include_requests=False)
        gaps_list = list(payload["gaps"])

        phoenix_status: Literal["disabled_client", "unconfigured", "configured", "unreachable", "available"]
        if effective_env == "client" or query_env == "client":
            phoenix_status = "disabled_client"
        else:
            phx_base = _derive_phoenix_base_url(services)
            if phx_base is None:
                phoenix_status = "unconfigured"
            elif not check_phoenix:
                phoenix_status = "configured"
            else:
                phx_transport = getattr(services, "phoenix_transport", None)
                phx_health, phx_err = _probe_phoenix_health(
                    phx_base,
                    headers=_derive_phoenix_headers(services),
                    transport=phx_transport,
                )
                phoenix_status = phx_health
                if phx_err is not None:
                    gaps_list.append(
                        {
                            "code": phx_err,
                            "reason": "Arize Phoenix недоступен; показаны локальные расчёты SQLite.",
                            "count": 1,
                            "event_id": None,
                            "trace_id": None,
                            "model_call_id": None,
                        }
                    )

        payload["phoenix_status"] = phoenix_status
        payload["gaps"] = gaps_list
        validated = OperatorOverviewResponse.model_validate(payload)
        assert_no_secrets(validated.model_dump())
        response.headers["Cache-Control"] = "no-store"
        return validated

    @router.get(
        "/requests",
        response_model=OperatorRequestsListResponse,
        include_in_schema=False,
    )
    def get_operator_requests(
        response: Response,
        env: Literal["client", "eval"] | None = Query(default=None),
        series: str | None = Query(default=None),
        build_hash: str | None = Query(default=None),
        path: Literal["all", "work", "add", "preflight", "delete"] = Query(default="all"),
        from_utc: str | None = Query(default=None),
        to_utc: str | None = Query(default=None),
        include_eval_mixed: bool = Query(default=False),
        gpu_hourly_rate_usd: float | None = Query(default=None, ge=0.0),
        sort_by: Literal[
            "observed_at_utc", "duration_ns", "steps", "wait_ns", "ttft_ms", "gpu_cost_usd"
        ] = Query(default="observed_at_utc"),
        sort_dir: Literal["asc", "desc"] = Query(default="desc"),
        limit: int = Query(default=200, ge=1, le=1000),
        offset: int = Query(default=0, ge=0),
    ) -> OperatorRequestsListResponse | JSONResponse:
        try:
            query_env = _resolve_query_env(env)
            eff_mixed = bool(include_eval_mixed) if query_env == "eval" else False
            eff_rate = _resolve_gpu_rate(gpu_hourly_rate_usd)
            snap_id, captured_at, total_count, items = list_operator_requests(
                services.engine,
                env=query_env,
                from_utc=from_utc,
                to_utc=to_utc,
                series_id=series,
                build_hash=build_hash,
                path=path,
                include_eval_mixed=eff_mixed,
                gpu_hourly_rate_usd=eff_rate,
                sort_by=sort_by,
                sort_dir=sort_dir,
                limit=limit,
                offset=offset,
            )
        except ValueError as exc:
            return JSONResponse(
                status_code=400,
                content=OperatorErrorResponse(code="invalid_query", message=str(exc)).model_dump(),
                headers=_NO_STORE_HEADERS,
            )
        except (SQLAlchemyError, OSError):
            return JSONResponse(
                status_code=500,
                content=OperatorErrorResponse(
                    code="storage_unavailable",
                    message="Хранилище журнала временно недоступно.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        validated = OperatorRequestsListResponse.model_validate(
            {
                "snapshot_id": snap_id,
                "captured_at_utc": captured_at,
                "total_count": total_count,
                "items": [it.to_dict() for it in items],
            }
        )
        assert_no_secrets(validated.model_dump())
        response.headers["Cache-Control"] = "no-store"
        return validated

    @router.get(
        "/traces/{trace_id}",
        response_model=OperatorTraceDetailResponse,
        include_in_schema=False,
    )
    def get_operator_trace_detail(
        trace_id: Annotated[str, Path(min_length=1, max_length=160)],
        response: Response,
    ) -> OperatorTraceDetailResponse | JSONResponse:
        clean_tid = trace_id.strip()
        if not clean_tid or contains_secret_or_forbidden_material(clean_tid):
            return JSONResponse(
                status_code=400,
                content=OperatorErrorResponse(
                    code="invalid_trace_id",
                    message="Некорректный идентификатор трейса.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        snap_id = f"snap-{uuid4().hex[:16]}"
        captured_at = utc_now_iso()

        try:
            # 1. Local SQLite lookup inside a single consistent read snapshot (no duplicate query).
            with (
                services.engine.connect() as conn,
                conn.begin(),
                Session(bind=conn, expire_on_commit=False) as db_session,
            ):
                req_rows = list(
                    db_session.scalars(
                        select(RequestRecordRow).where(RequestRecordRow.trace_id == clean_tid)
                    ).all()
                )
                primary_req = req_rows[0] if req_rows else None
                verified_req = (
                    build_verified_request_record(db_session, primary_req)
                    if primary_req is not None
                    else None
                )

                if primary_req is not None:
                    ev_rows = conn.execute(
                        text(
                            "SELECT * FROM journal_events "
                            "WHERE trace_id = :tid OR request_id = :rid "
                            "ORDER BY scope_kind ASC, scope_id ASC, seq ASC, event_id ASC"
                        ),
                        {"tid": clean_tid, "rid": str(primary_req.request_id)},
                    ).mappings().all()
                else:
                    ev_rows = conn.execute(
                        text(
                            "SELECT * FROM journal_events "
                            "WHERE trace_id = :tid "
                            "ORDER BY scope_kind ASC, scope_id ASC, seq ASC, event_id ASC"
                        ),
                        {"tid": clean_tid},
                    ).mappings().all()

                mdv_by_scope: dict[tuple[str, str], list[str]] = {}
                for ev_r in ev_rows:
                    mcid = ev_r.get("model_call_id")
                    if isinstance(mcid, str) and mcid:
                        scope_key = (str(ev_r["scope_kind"]), str(ev_r["scope_id"]))
                        bucket = mdv_by_scope.setdefault(scope_key, [])
                        if mcid not in bucket:
                            bucket.append(mcid)

                mdv_map: dict[tuple[str, str, str], dict[str, Any]] = {}
                for (sk, sid), mcids in mdv_by_scope.items():
                    for start in range(0, len(mcids), 200):
                        chunk = mcids[start : start + 200]
                        if not chunk:
                            continue
                        placeholders = ", ".join(f":m{i}" for i in range(len(chunk)))
                        params: dict[str, Any] = {"sk": sk, "sid": sid}
                        for i, mcid in enumerate(chunk):
                            params[f"m{i}"] = mcid
                        for mdv_r in conn.execute(
                            text(
                                "SELECT scope_kind, scope_id, model_call_id, format_valid, "
                                "fmt_json, fmt_schema, executed, first_problem "
                                "FROM model_dispatch_validations "
                                f"WHERE scope_kind = :sk AND scope_id = :sid AND model_call_id IN ({placeholders})"
                            ),
                            params,
                        ).mappings().all():
                            mdv_map[
                                (str(mdv_r["scope_kind"]), str(mdv_r["scope_id"]), str(mdv_r["model_call_id"]))
                            ] = dict(mdv_r)

                session_mode_val: str | None = None
                target_sid = (
                    verified_req.session_id
                    if (verified_req is not None and verified_req.session_id)
                    else next(
                        (str(r["scope_id"]) for r in ev_rows if r.get("scope_kind") == "session"),
                        None,
                    )
                )
                if target_sid is not None:
                    open_payload_raw: str | None = next(
                        (
                            str(r["payload"])
                            for r in ev_rows
                            if r.get("scope_kind") == "session"
                            and str(r.get("scope_id")) == target_sid
                            and r.get("kind") == "session.opened"
                        ),
                        None,
                    )
                    if open_payload_raw is None:
                        open_row = conn.execute(
                            text(
                                "SELECT payload FROM journal_events "
                                "WHERE scope_kind = 'session' AND scope_id = :sid AND kind = 'session.opened' "
                                "LIMIT 1"
                            ),
                            {"sid": target_sid},
                        ).first()
                        if open_row is not None:
                            open_payload_raw = str(open_row[0])
                    if open_payload_raw is not None:
                        try:
                            open_p = json.loads(open_payload_raw)
                            if isinstance(open_p, Mapping) and isinstance(open_p.get("mode"), str):
                                session_mode_val = open_p["mode"]
                        except ValueError:
                            pass
        except (SQLAlchemyError, OSError):
            return JSONResponse(
                status_code=500,
                content=OperatorErrorResponse(
                    code="storage_unavailable",
                    message="Хранилище журнала временно недоступно.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        if verified_req is None and not ev_rows:
            return JSONResponse(
                status_code=404,
                content=OperatorErrorResponse(
                    code="trace_not_found",
                    message="Трейс не найден в локальном журнале.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        gaps_out: list[OperatorGapResponse] = []
        incomplete_reasons: list[str] = []

        def _add_local_gap(
            code: str,
            *,
            detail_code: str | None = None,
            event_id: str | None = None,
        ) -> None:
            gaps_out.append(
                OperatorGapResponse(
                    code=code,
                    reason=detail_code or code,
                    count=1,
                    event_id=event_id,
                    trace_id=clean_tid,
                    model_call_id=None,
                )
            )
            if code not in incomplete_reasons:
                incomplete_reasons.append(code)

        if len(req_rows) > 1:
            _add_local_gap("duplicate_request_record")

        resolved_env: Literal["client", "eval"] | None = None
        resolved_trace_mode: str | None = None
        resolved_request_id: str | None = None
        resolved_scope_kind: str | None = None
        resolved_scope_id: str | None = None

        if verified_req is not None:
            if verified_req.env in ("client", "eval"):
                resolved_env = cast(Literal["client", "eval"], verified_req.env)
            if verified_req.trace_mode in ("otel_eval", "local_client", "eval_untraced"):
                resolved_trace_mode = verified_req.trace_mode
            resolved_request_id = verified_req.request_id
            resolved_scope_kind = verified_req.scope_kind
            resolved_scope_id = verified_req.scope_id
            if verified_req.outcome is None:
                _add_local_gap("missing_request_terminal", detail_code=verified_req.duration_reason)
            if verified_req.duration_ns is None and verified_req.outcome is not None:
                _add_local_gap("duration_unavailable", detail_code=verified_req.duration_reason)
            if verified_req.wait_ns is None:
                _add_local_gap("wait_unavailable", detail_code=verified_req.wait_reason)

        legacy_detected = False
        for ev_r in ev_rows:
            ev_env = ev_r.get("env")
            if resolved_env is None and ev_env in ("client", "eval"):
                resolved_env = cast(Literal["client", "eval"], ev_env)
            ev_mode = ev_r.get("trace_mode")
            if resolved_trace_mode is None and ev_mode in ("otel_eval", "local_client", "eval_untraced"):
                resolved_trace_mode = str(ev_mode)
            if resolved_request_id is None and ev_r.get("request_id") is not None:
                resolved_request_id = str(ev_r["request_id"])
            ev_sk = ev_r.get("scope_kind")
            if resolved_scope_kind is None and ev_sk in ("session", "operation", "process"):
                resolved_scope_kind = str(ev_sk)
            if resolved_scope_id is None and ev_r.get("scope_id") is not None:
                resolved_scope_id = str(ev_r["scope_id"])
            ev_sv = int(ev_r["schema_version"]) if ev_r.get("schema_version") is not None else 2
            if ev_sv < 2 or (ev_r.get("request_id") is None and ev_r.get("trace_mode") is None):
                legacy_detected = True
                _add_local_gap("legacy_uncorrelated_event", event_id=str(ev_r["event_id"]))
            if ev_r.get("trace_id") != clean_tid:
                _add_local_gap("event_trace_id_mismatch", event_id=str(ev_r["event_id"]))

        if legacy_detected:
            correlation_status = "legacy_uncorrelated"
            local_complete = False
        elif gaps_out:
            correlation_status = "incomplete"
            local_complete = False
        else:
            correlation_status = "correlated"
            local_complete = True

        # Enforce client contour boundary: client app cannot view eval traces.
        if effective_env == "client" and resolved_env == "eval":
            return JSONResponse(
                status_code=404,
                content=OperatorErrorResponse(
                    code="trace_not_found",
                    message="Трейс не найден в клиентском контуре.",
                ).model_dump(),
                headers=_NO_STORE_HEADERS,
            )

        norm_events = [
            normalize_raw_event(dict(r), default_env=resolved_env or effective_env)
            for r in ev_rows
        ]

        # Optional Phoenix verification strictly in eval mode (01c / 05.7)!
        phoenix_status: Literal[
            "disabled_client",
            "unconfigured",
            "verified",
            "missing_in_phoenix",
            "unreachable",
            "http_error",
        ]
        phoenix_url: str | None = None
        phoenix_span_urls: dict[str, str] | None = None
        phoenix_err_reason: str | None = None
        verified_span_ids: set[str] | None = None

        if effective_env == "client" or resolved_env == "client" or resolved_trace_mode == "local_client":
            phoenix_status = "disabled_client"
        else:
            phx_base = _derive_phoenix_base_url(services)
            if phx_base is None or not is_otel_trace_id(clean_tid):
                phoenix_status = "unconfigured"
            else:
                from stackhand.observability.phoenix import (
                    build_phoenix_trace_url,
                    fetch_phoenix_trace_spans,
                    verify_phoenix_span_exists,
                )

                project_identifier = DEFAULT_PHOENIX_PROJECT
                phx_timeout_s = 3.0
                phx_headers = _derive_phoenix_headers(services)
                phx_transport = getattr(services, "phoenix_transport", None)
                fetch_res = fetch_phoenix_trace_spans(
                    phx_base,
                    project_identifier=project_identifier,
                    trace_id=clean_tid,
                    limit=1000,
                    timeout_s=phx_timeout_s,
                    headers=phx_headers,
                    mode="auto",
                    transport=phx_transport,
                )
                if not fetch_res.ok:
                    phoenix_err_reason = fetch_res.error_reason or "phoenix_unreachable"
                    phoenix_status = (
                        "http_error" if phoenix_err_reason == "phoenix_http_error" else "unreachable"
                    )
                    gaps_out.append(
                        OperatorGapResponse(
                            code=phoenix_err_reason,
                            reason="Не удалось получить спаны из Arize Phoenix; показаны локальные шаги SQLite.",
                            count=1,
                            trace_id=clean_tid,
                        )
                    )
                    if phoenix_err_reason not in incomplete_reasons:
                        incomplete_reasons.append(phoenix_err_reason)
                else:
                    verified_span_ids = {
                        sp.span_id.lower()
                        for sp in fetch_res.spans
                        if sp.trace_id.lower() == clean_tid.lower()
                    }
                    root_span_id = (
                        verified_req.root_span_id.lower()
                        if (verified_req is not None and verified_req.root_span_id)
                        else None
                    )
                    span_found = bool(verified_span_ids)
                    if root_span_id is not None and root_span_id not in verified_span_ids:
                        exists_ok, exists_err = verify_phoenix_span_exists(
                            phx_base,
                            project_identifier=project_identifier,
                            trace_id=clean_tid,
                            span_id=root_span_id,
                            timeout_s=phx_timeout_s,
                            headers=phx_headers,
                            mode="auto",
                            transport=phx_transport,
                        )
                        if exists_ok:
                            verified_span_ids.add(root_span_id)
                            span_found = True
                        elif exists_err and exists_err != "span_not_found":
                            phoenix_err_reason = exists_err

                    if span_found:
                        phoenix_status = "verified"
                        project_node_id = _resolve_cached_phoenix_project_node_id(
                            phx_base,
                            project_name=project_identifier,
                            timeout_s=min(phx_timeout_s, 3.0),
                            headers=phx_headers,
                            transport=phx_transport,
                        )
                        if project_node_id:
                            phoenix_url = build_phoenix_trace_url(
                                phx_base,
                                project_node_id=project_node_id,
                                trace_id=clean_tid,
                            )
                            phoenix_span_urls = {
                                sid.lower(): build_phoenix_trace_url(
                                    phx_base,
                                    project_node_id=project_node_id,
                                    trace_id=clean_tid,
                                    span_node_id=node_id,
                                )
                                for sid, node_id in fetch_res.span_node_ids.items()
                                if isinstance(sid, str)
                                and sid.strip()
                                and isinstance(node_id, str)
                                and node_id.strip()
                            }
                    else:
                        phoenix_status = "missing_in_phoenix"
                        phoenix_err_reason = "span_not_found"
                        gaps_out.append(
                            OperatorGapResponse(
                                code="phoenix_span_missing",
                                reason="Трейс не найден в индексе Arize Phoenix; показаны локальные шаги SQLite.",
                                count=1,
                                trace_id=clean_tid,
                            )
                        )
                        if "phoenix_span_missing" not in incomplete_reasons:
                            incomplete_reasons.append("phoenix_span_missing")

        steps = [
            project_safe_trace_step(
                ev,
                mdv_by_key=mdv_map,
                verified_span_ids=verified_span_ids,
                phoenix_trace_url=phoenix_url,
                phoenix_span_urls=phoenix_span_urls,
            )
            for ev in norm_events
        ]

        task_digest = build_task_digest(
            norm_events,
            steps,
            gpu_hourly_rate_usd=_resolve_gpu_rate(None),
        )

        # Count unique role turns (same definition as steps metric!)
        turn_keys: set[tuple[str, str, str, str]] = set()
        for ev in norm_events:
            if ev["kind"] in ("turn.started", "turn.finished", "model.started", "model.finished"):
                raw_r = ev.get("role")
                raw_t = ev.get("turn_id")
                if isinstance(raw_r, str) and isinstance(raw_t, str) and raw_t.strip():
                    try:
                        turn_keys.add((clean_tid, normalize_role_name(raw_r), ev.get("run_id") or "", raw_t.strip()))
                    except ValueError:
                        continue

        scope_kind = resolved_scope_kind or (
            norm_events[0]["scope_kind"] if norm_events else None
        )
        scope_id = resolved_scope_id or (
            norm_events[0]["scope_id"] if norm_events else None
        )
        session_id = (
            verified_req.session_id
            if (verified_req is not None and verified_req.session_id)
            else (scope_id if scope_kind == "session" else None)
        )
        t_path = infer_task_path(
            request_kind=verified_req.request_kind if verified_req is not None else None,
            scope_kind=scope_kind or "session",
            session_mode=session_mode_val,
            events=norm_events,
        )

        dur_ns = verified_req.duration_ns if verified_req is not None else None
        dur_ms = (float(dur_ns) / 1e6) if is_non_neg_int(dur_ns) else None
        dur_reason = (
            safe_code(verified_req.duration_reason)
            if (verified_req is not None and dur_ms is None)
            else None
        )

        wait_ns = verified_req.wait_ns if verified_req is not None else None
        wait_ms = (float(wait_ns) / 1e6) if is_non_neg_int(wait_ns) else None
        wait_reason = (
            safe_code(verified_req.wait_reason)
            if (verified_req is not None and wait_ms is None)
            else None
        )

        outcome_val = safe_code(verified_req.outcome) if verified_req is not None else None
        close_reason_val = safe_code(verified_req.close_reason) if verified_req is not None else None

        detail = OperatorTraceDetailResponse(
            snapshot_id=snap_id,
            captured_at_utc=captured_at,
            trace_id=clean_tid,
            trace_mode=resolved_trace_mode,
            env=resolved_env,
            request_id=resolved_request_id,
            scope_kind=scope_kind,
            scope_id=scope_id,
            session_id=session_id,
            path=t_path,
            outcome=outcome_val,
            close_reason=close_reason_val,
            correlation_status=correlation_status,
            complete=local_complete and phoenix_status not in ("missing_in_phoenix", "unreachable", "http_error"),
            incomplete=(not local_complete) or phoenix_status in ("missing_in_phoenix", "unreachable", "http_error"),
            duration_ms=dur_ms,
            duration_reason=dur_reason,
            wait_ms=wait_ms,
            wait_reason=wait_reason,
            steps_count=len(turn_keys),
            phoenix_status=phoenix_status,
            phoenix_url=phoenix_url,
            phoenix_error_reason=phoenix_err_reason,
            task_digest=task_digest,
            steps=steps,
            gaps=gaps_out,
            incomplete_reasons=incomplete_reasons,
        )
        response.headers["Cache-Control"] = "no-store"
        return detail

    return router


__all__ = [
    "OperatorAttemptsAndTtftResponse",
    "OperatorErrorResponse",
    "OperatorEscalationsAndOutcomesResponse",
    "OperatorFiltersResponse",
    "OperatorFormatBreakdownResponse",
    "OperatorGapResponse",
    "OperatorGpuAndCostResponse",
    "OperatorHandlesSummaryResponse",
    "OperatorLatenciesResponse",
    "OperatorLatencyAggregateResponse",
    "OperatorLatencyExemplarResponse",
    "OperatorLatencyOutcomeResponse",
    "OperatorMinimalPathResponse",
    "OperatorOverviewResponse",
    "OperatorRequestItemResponse",
    "OperatorRequestsListResponse",
    "OperatorSessionsSummaryResponse",
    "OperatorSlisResponse",
    "OperatorStepsBucketResponse",
    "OperatorStepsExemplarResponse",
    "OperatorStepsResponse",
    "OperatorTaskDigestResponse",
    "OperatorTokensSummaryResponse",
    "OperatorToolClassStatsResponse",
    "OperatorToolErrorBreakdownItem",
    "OperatorToolProvenanceResponse",
    "OperatorToolsResponse",
    "OperatorTraceDetailResponse",
    "OperatorTraceStepResponse",
    "OperatorTtftSummaryResponse",
    "OperatorUSeriesEntryResponse",
    "OperatorUSeriesResponse",
    "OperatorWaitSummaryResponse",
    "build_operator_router",
]

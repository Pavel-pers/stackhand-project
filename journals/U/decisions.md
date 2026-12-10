# Group U — Technical & Contract Decisions

## UD-001 · Package Layout & Export Boundary for `stackhand.app` (U-P1)
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** Cohesive submodules `db.py`, `servers.py`, `journal.py`, `examples.py` re-exported from `stackhand/app/__init__.py`.

## UD-002 · Public Cursor (`public_seq`) vs Technical Journal Sequence (`seq`)
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** Separate contiguous per-scope `seq` (technical journal) and per-session `public_seq` (SSE/archive); archive `events` excludes transient `status` while preserving cursor gaps.

## UD-003 · Fixed-Width UTC Timestamps, Immutable Journal Events & SQLite `ev` View
- **Date:** 2026-12-10 · **Phase:** U-P1 (extended in U-P3)
- **Decision:** Normalize all timezone-aware `ts` values to UTC fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ`; record post-reply dispatcher verdicts in `model_dispatch_validations`; expose SQLite `VIEW ev` merging `format_valid`, excluding `is_fixture = 1`, normalizing unknown status to `NULL`, and exposing `series_id` + correlation columns alongside `env, kind, ts, payload`.

## UD-004 · Single Terminal Tool Outcome & Permanent `server_id` Retirement
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** Partial UNIQUE index on `(scope_kind, scope_id, COALESCE(run_id, ''), call_id) WHERE kind IN ('tool.finished', 'tool.rejected') AND call_id IS NOT NULL`; permanent append-only `allocated_server_ids` ledger.

## UD-005 · Dual Card Key Format Alignment with Group A (`CardFields`) & U03 Public API
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** `CardDraft` accepts both hyphenated (`roles-context.md`) and snake_case (`session-api.md`) keys with `.to_graph_dict()` and `.to_public_dict()`.

## UD-006 · Public API Single-Sourcing with Group A (`A-01`), Real LangGraph `InMemorySaver`, & Lock-Scoped Atomic Transitions (U-P2)
- **Date:** 2026-12-10 · **Phase:** U-P2
- **Decision:** Single-source `CloseReason`, `GraphMode`, `WaitKind`, and `allowed_inputs_for_wait` from `stackhand.agents`; run background tasks on real `langgraph` (`StateGraph`, `InMemorySaver`, `interrupt()`, `Command(resume=...)`) with post-confirm dedicated install node; hold `asyncio.Lock` strictly around fast transitions (`command_id` first -> wait/admission validation -> atomic consume/protected-phase/receipt).

## UD-007 · FastAPI `StreamingResponse` SSE & OpenAPI-Driven TypeScript Client Generation (U-P2)
- **Date:** 2026-12-10 · **Phase:** U-P2
- **Decision:** Implement `GET /sessions/{sid}/events` via `StreamingResponse(..., media_type="text/event-stream")` subscribing queue before backlog read with `Last-Event-ID` priority over `after`; export all REST/error/event schemas into `frontend/openapi.json` -> `openapi-typescript` -> `frontend/src/api/generated.ts` + `types.ts` compiled cleanly with `tsc --noEmit`.

## UD-008 · Client vs Stand Environment Isolation, Loopback Phoenix OTLP, & RD-003 Parameterized GPU Cost (U-P3)
- **Date:** 2026-12-10 · **Phase:** U-P3
- **Decision:**
  1. `AppRuntimeConfig` strictly forbids `tracing_enabled=True`, `phoenix_otlp_endpoint`, `phoenix_api_key`, or `external_judge_allowed=True` when `env == "client"`. `TelemetryRecorder` instantiates zero OTel exporters in client mode and an isolated `TracerProvider` in stand (`eval`) mode (supporting both `InMemorySpanExporter` in offline unit tests and `OTLPSpanExporter` against the SSH-tunneled loopback Arize Phoenix at `http://127.0.0.1:6006/v1/traces`, with optional `SecretStr` auth header never serialized or logged).
  2. Starlette `StaticFiles(html=True)` mounts strictly AFTER all REST/SSE/OpenAPI routes on `create_app(...)` so one `127.0.0.1` uvicorn port serves built static frontend + REST + SSE without shadowing API routes or changing OpenAPI schema.
  3. `compute_resource_stats` defaults `gpu_hourly_rate_usd=0.50` per **RD-003** (parameterized so unit checks like `$0.35/h` in `U-P3-T09` and stand cost calculations both pass exact values) and strictly computes GPU hours ONLY from measured GPU fields (`gpu_time_ns`/`gpu_ms`), returning `None` whenever GPU measurements are absent (never substituting client `elapsed_ns` or Ollama engine durations).
  4. `export_observations_bundle` strictly blocks `env="client"` exports (`ClientDataExportForbiddenError`), enforces `seq` contiguity & completeness proofs (`ScopeCompleteness`), scrubs/rejects secret keys before writing, and validates replayed returns directly against real Group H `Observation` / `HandleError` with `replay_is_fixture=True`.
- **Rationale:** Guarantees customer data never leaves the company perimeter, preserves strict SLI/cost accuracy for ADR 008 model selection, and gives Group E a clean, self-verifying pre-cleanup observations export & offline replay harness.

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
- **Decision:** Single-source `CloseReason`, `GraphMode`, `WaitKind`, and `allowed_inputs_for_wait` from `stackhand.agents`; run background tasks on real `langgraph` (`StateGraph`, `InMemorySaver`, `interrupt()`, `Command(resume=...)`) with post-confirm dedicated install node; hold `asyncio.Lock` strictly around fast transitions.

## UD-007 · FastAPI `StreamingResponse` SSE & OpenAPI-Driven TypeScript Client Generation (U-P2)
- **Date:** 2026-12-10 · **Phase:** U-P2
- **Decision:** Implement `GET /sessions/{sid}/events` via `StreamingResponse(..., media_type="text/event-stream")` subscribing queue before backlog read with `Last-Event-ID` priority over `after`; export all REST/error/event schemas into `frontend/openapi.json` -> `openapi-typescript` -> `frontend/src/api/generated.ts` + `types.ts`.

## UD-008 · Client vs Stand Environment Isolation, Loopback Phoenix OTLP, & RD-003 Parameterized GPU Cost (U-P3)
- **Date:** 2026-12-10 · **Phase:** U-P3
- **Decision:** Strictly block tracing/Phoenix/external judge in `env="client"`; isolate `TracerProvider` in `env="eval"` (live verified against `http://127.0.0.1:6006/v1/traces`); mount `StaticFiles(html=True)` after API routes; parameterize `gpu_hourly_rate_usd=0.50` (RD-003) using measured-only GPU fields; block `env="client"` in `export_observations_bundle` and validate replayed returns against real Group H `Observation`/`HandleError`.

## UD-009 · Real `H04PreflightChecker`, `LangGraphSessionRunner(recursion_limit=1000)`, & Production React 19 Client Architecture (U-P4)
- **Date:** 2026-12-10 · **Phase:** U-P4
- **Decision:**
  1. Wire `H04PreflightChecker` (`stackhand/app/preflight.py`) directly to merged `stackhand.handles.ssh` (`Connection`, `HostReader.preflight`, `ProfileInstallPolicies`), enforcing `known_hosts`, canonical `retry_delay_s=5.0` default, safe Russian 422 error mapping, and explicit SSH-key scrubbing.
  2. Raise `LangGraphSessionRunner` default `recursion_limit` from LangGraph's `25` to configurable `1000` (validated `>= 1`, passed to `ainvoke` in both `start()` and `resume()`), per Senior A coordination so 15-delegate work turns, 40-read inspection turns, and 400-call add sessions never hit `GraphRecursionError`.
  3. Build `frontend/` strictly on generated OpenAPI types (`src/api/generated.ts` + `types.ts` + `client.ts`), preserving CSS tokens/responsive layout/a11y from `docs/mockups/Stackhand-S00..S07.html` with zero demo chrome, multiline masked SSH key `<textarea>` preserving `\n` (never `<input type="password">` or browser storage), monotonic `requestSeq` + `AbortController` race guards on server detail fetches, `(session_id, seq)` SSE dedup + single-stream reconnect, `(session_id, wait_id)` reply draft isolation, and `tsBuildInfoFile` inside `node_modules/.tmp/` so `tsc -b` keeps git working tree clean.
- **Rationale:** Completes the full production UI shell + workspace chat + servers/preflight path without technical debt, while keeping `AddSessionBody` cleanly extensible for interactive card confirmation & `H13` installation in `U-P5`.

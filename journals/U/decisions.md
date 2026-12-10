# Group U — Technical & Contract Decisions

## UD-001 · Package Layout & Export Boundary for `stackhand.app` (U-P1)
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Organize `stackhand/app/` into clean cohesive submodules with stable public exports re-exported from `stackhand/app/__init__.py`: `db.py`, `servers.py`, `journal.py`, `examples.py`.
- **Rationale:** Keeps every contract boundary explicit, enforces `ssh_key` physical exclusion from non-transport SQL queries, aligns `ts` and `ev` with `operations.md` SQL from Day 1, and lets U-P2 wire FastAPI routes directly onto `ServerRepository` and `JournalStore`.

## UD-002 · Public Cursor (`public_seq`) vs Technical Journal Sequence (`seq`)
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Every journal event receives a contiguous per-`(scope_kind, scope_id)` technical `seq`; public session events (`status`, `question`, `card`, `message`, `closed`) additionally receive a contiguous per-session `public_seq`. Archive `events` excludes transient `status` (preserving cursor gaps) while `closed` is exposed both as snapshot `closed` and terminal SSE event at its `public_seq`.
- **Rationale:** Satisfies `session-api.md` and `journal.md` simultaneously and makes SSE `after` / `Last-Event-ID` exact.

## UD-003 · Fixed-Width UTC Timestamps, Immutable Journal Events & SQLite `ev` View
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Normalize all timezone-aware `ts` values to UTC fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ`; record post-reply dispatcher parse verdicts in append-only `model_dispatch_validations` and expose SQLite `VIEW ev` merging linked `format_valid`, excluding `is_fixture = 1`, and normalizing unknown status to `NULL`.
- **Rationale:** Preserves append-only journal immutability while executing verbatim `operations.md` SLI SQL without U-P3 schema migration.

## UD-004 · Single Terminal Tool Outcome & Permanent `server_id` Retirement
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Enforce single terminal tool outcome via partial UNIQUE index on `(scope_kind, scope_id, COALESCE(run_id, ''), call_id) WHERE kind IN ('tool.finished', 'tool.rejected') AND call_id IS NOT NULL`; keep `servers` for active rows (`UNIQUE(conn_ip)`) and track all ever-allocated `server_id`s permanently in `allocated_server_ids`.
- **Rationale:** Database-level enforcement of both U01/U02 invariants.

## UD-005 · Dual Card Key Format Alignment with Group A (`CardFields`) & U03 Public API
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** `CardDraft` / `build_confirmation_card` accepts either hyphenated (`roles-context.md` / Group A `CardFields`) or snake_case (`session-api.md`) keys, enforces all U01 bounds, and exposes `.to_graph_dict()` and `.to_public_dict()`.
- **Rationale:** Zero friction at the A↔U confirmation card boundary.

## UD-006 · Public API Single-Sourcing with Group A (`A-01`), Real LangGraph `InMemorySaver`, & Lock-Scoped Atomic Transitions (U-P2)
- **Date:** 2026-12-10
- **Phase:** U-P2
- **Decision:**
  1. Single-source `CloseReason`, `GraphMode`, `WaitKind`, and wait-to-input validation directly from merged `stackhand.agents.types` and `stackhand.agents.roles.allowed_inputs_for_wait(...)` inside `stackhand/app/schemas.py` and `stackhand/app/sessions.py`.
  2. Run background sessions on real `langgraph` (`StateGraph` + `InMemorySaver` + `interrupt()`/`Command(resume=...)`), isolating installation into a dedicated post-confirm graph node (never inside the `interrupt()` node) and passing non-serializable services via `config["configurable"]["runtime"]` (`SessionRuntimeContext`).
  3. Hold the in-process `asyncio.Lock` strictly around fast state transitions (`command_id` lookup FIRST -> admission/active/replacement or `wait_id` check -> atomic wait consumption, protected install flag + `status(can_stop=false)`, receipt capture) and run all slow graph/host I/O and SSE streaming outside the lock.
- **Rationale:** Guarantees single-delivery idempotency even under concurrent `confirm` requests or post-close retries (`U-P2-T08`, `U-P2-T15`), prevents re-triggering install on LangGraph wait-node replay (`operations.md`), and prevents lock starvation during slow reads/installs.

## UD-007 · FastAPI `StreamingResponse` SSE & OpenAPI-Driven TypeScript Client Generation (U-P2)
- **Date:** 2026-12-10
- **Phase:** U-P2
- **Decision:**
  1. Implement `GET /sessions/{sid}/events` via FastAPI `StreamingResponse(..., media_type="text/event-stream")` (avoiding `sse-starlette`'s global `AppStatus.should_exit_event` multi-event-loop shutdown hazard), subscribing the per-connection `asyncio.Queue` BEFORE snapshotting missed public events (`seq > effective_after`) and honoring `Last-Event-ID` priority over `after`, while returning 409 before opening the stream for invalid cursors.
  2. Export all REST, error, snapshot, and all 5 SSE event data schemas into `frontend/openapi.json` via `python -m stackhand.app.openapi_export`, generate `frontend/src/api/generated.ts` via `openapi-typescript`, and provide ergonomic typed wrappers + `encodeServerIdPath` (`encodeURIComponent`) in `frontend/src/api/types.ts` compiled cleanly with strict `tsc --noEmit` (without modifying Root-locked `frontend/package.json` or `package-lock.json`).
- **Rationale:** Guarantees gap-free/duplicate-free SSE reconnection over real TCP/uvicorn streams (`U-P2-T10`) and end-to-end compile-time type safety across backend OpenAPI and frontend TypeScript (`U-P2-T16`), ready for `U-P4..U-P6`.

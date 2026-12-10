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
- **Decision:** Strictly block tracing/Phoenix/external judge in `env="client"`; isolate `TracerProvider` in `env="eval"` (verified live in `U-P3`, `I-5` 12/12 Ollama attempts, and `I-6` Part 1 bit-for-bit R-7/GPU-cost parity); mount `StaticFiles(html=True)` after API routes; parameterize `gpu_hourly_rate_usd=0.50` (RD-003); block `env="client"` in `export_observations_bundle` and validate replayed returns against real Group H `Observation`/`HandleError`.

## UD-009 · Real `H04PreflightChecker`, `LangGraphSessionRunner(recursion_limit=1000)`, & Production React 19 Client Architecture (U-P4)
- **Date:** 2026-12-10 · **Phase:** U-P4
- **Decision:** Wire `H04PreflightChecker` onto `stackhand.handles.ssh.HostReader.preflight`; raise `LangGraphSessionRunner` default `recursion_limit` to `1000` (closed `A-04` 15/16 delegate `DC-A03-03`); build production React 19/TS/Vite 6 client strictly over generated OpenAPI types without demo chrome.

## UD-010 · `InstallCommitCoordinator` (`U09`), Strict `InstallReceipt` Validation, RD-005 Timeouts, & Interactive `CardReviewPanel` (`U08`) (U-P5)
- **Date:** 2026-12-10 · **Phase:** U-P5
- **Decision:** Centralize U09 install/reconcile/compensate in `stackhand/app/install.py` with RD-005 defaults (`120 s` install / `60 s` rollback & uninstall), `H04RightsRechecker`, strict `validate_install_receipt`, and `CardReviewPanel.tsx`.

## UD-011 · `ServerDeletionService` (`U10`), Stale-Compensation Guard, & Zero-Restart Outage Recovery (`U11`) (U-P6)
- **Date:** 2026-12-10 · **Phase:** U-P6
- **Decision:**
  1. Encapsulate `DELETE /servers/{server_id}` orchestration in `stackhand/app/removal.py` (`ServerDeletionService`) with per-`server_id` ref-counted `asyncio.Lock` serialization (preventing duplicate concurrent uninstalls), RD-005 `uninstall_timeout_s=60.0` via `asyncio.wait_for`, backward-compatible `supported_tags` pass-through to `ServerRemover` (`H14`), guaranteed SQLite row deletion + permanent `server_id` retirement across clean/unreachable/partial/timeout outcomes, clear secret-scrubbed Russian warnings, and operation-scoped `server.deleted` journal persistence with JSON fallback logging.
  2. Add `ServerRepository.is_server_id_retired` and guarded `InstallCommitCoordinator.compensate_install(operation_id=..., server_id=...)` so delayed compensation from a retired or superseded operation can NEVER touch a freshly re-added server at the same canonical IP.
  3. Harden `SessionManager` (`_close_session_internal_error_locked` + pre-execution storage failure guards in `submit_input` and `create_session`) so SQLite or inference outages before/during request processing close the session cleanly with `internal_error` + `"Внутренняя ошибка, попробуйте снова"` + secret-free JSON fallback log, clear `active_session_id = None` with zero LLM/delegate calls, and allow subsequent chats to recover cleanly WITHOUT restarting FastAPI.
  4. Enforce exact `frontend-servers.md` delete-modal focus restoration (cancel -> exact tile `"Удалить"` button; post-delete -> next/prev tile or `"Добавить сервер"` on empty list), synchronous `isDeletingServerRef` double-click guard, and monotonic 8.5 s `.registry-warning` banner timers.
- **Rationale:** Gives `A-07`, `H-P7`, and `E-F06` (`F06-T07`, `F06-T18`) a rock-solid, pluggable `U10` deletion boundary and verifies every single §2.2 public outcome across backend and React UI.

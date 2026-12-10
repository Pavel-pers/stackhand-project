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
- **Decision:** Strictly block tracing/Phoenix/external judge in `env="client"`; isolate `TracerProvider` in `env="eval"` (verified live in both `U-P3` smoke & `I-5` 12/12 Ollama attempts); mount `StaticFiles(html=True)` after API routes; parameterize `gpu_hourly_rate_usd=0.50` (RD-003) using measured-only GPU fields; block `env="client"` in `export_observations_bundle` and validate replayed returns against real Group H `Observation`/`HandleError`.

## UD-009 · Real `H04PreflightChecker`, `LangGraphSessionRunner(recursion_limit=1000)`, & Production React 19 Client Architecture (U-P4)
- **Date:** 2026-12-10 · **Phase:** U-P4
- **Decision:** Wire `H04PreflightChecker` onto `stackhand.handles.ssh.HostReader.preflight`; raise `LangGraphSessionRunner` default `recursion_limit` to `1000` (closed `A-04` 15/16 delegate `DC-A03-03`); build production React 19/TS/Vite 6 client strictly over generated OpenAPI types without demo chrome.

## UD-010 · `InstallCommitCoordinator` (`U09`), Strict `InstallReceipt` Validation, RD-005 Timeouts, & Interactive `CardReviewPanel` (`U08`) (U-P5)
- **Date:** 2026-12-10 · **Phase:** U-P5
- **Decision:**
  1. Centralize the U09 installation-to-commit state machine in `stackhand/app/install.py` (`InstallCommitCoordinator`) with authoritative **RD-005** defaults (`DEFAULT_INSTALL_TIMEOUT_S = 120.0`, `DEFAULT_ROLLBACK_TIMEOUT_S = 60.0`, `DEFAULT_UNINSTALL_TIMEOUT_S = 60.0`), strict `validate_install_receipt` verifying every mandatory `(profile, src, kind, v, site, target, input)` with strict bool `new_write is True` and tz-aware `observed`, `H04RightsRechecker` wrapping `HostReader.recheck_install_rights`, independent-connection `reconcile_commit` + conditional `compensate_install` ONLY on proven absence with zero foreign IP conflict, and standalone `reconcile_interrupted_intent` (`install_started=False` always).
  2. Keep `JournalStore.record_system_error_safe(..., close_session=False)` non-terminal when called inside the coordinator so the graph/session runner remains the sole emitter of `session.closed`, and record `add.step` entries (`card_shown`, `card_decision`, `intent_saved`, `recheck_rights`, `install`, `install_reconcile`, `commit`, `commit_reconcile`, `commit_compensate`) without shifting `public_seq`.
  3. Build `CardReviewPanel.tsx` faithfully matching `frontend-servers.md` & `S04/S06/S07` (single `Возражение к карточке` textarea with `(sessionId, waitId)` draft isolation, dynamic `Подтвердить`/`Отправить возражение` toggle, separate `Отказаться` ignoring draft text, exact revision-3 warning, compact prior revisions with quotes, atomic protected install lock, `"Чат закрыт. Сервер не добавлен"` on `last_card`, and read-only add archive without local form summary or transient statuses).
- **Rationale:** Directly unblocks `A-06` (`A12`) with a battle-tested, race-proof U09 commit/reconciliation boundary while completing the entire add-server UX in `frontend/`.

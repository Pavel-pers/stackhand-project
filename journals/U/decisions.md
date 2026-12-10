# Group U — Technical & Contract Decisions

## UD-001 · Package Layout & Export Boundary for `stackhand.app` (U-P1)
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Organize `stackhand/app/` into clean cohesive submodules with stable public exports re-exported from `stackhand/app/__init__.py`:
  - `stackhand/app/db.py` — SQLAlchemy 2.x engine/session factory (`hide_parameters=True`, `PRAGMA foreign_keys=ON`, `PRAGMA busy_timeout`, WAL mode on file-backed SQLite checked prior to toggling for read-only DB safety, `BEGIN IMMEDIATE` write-transaction helper, independent `NullPool` connection helper for reconciliation).
  - `stackhand/app/servers.py` — ORM models (`ServerRow`, `InstallIntentRow`, `AllocatedServerIdRow`), canonical IP normalizer (rejecting IPv6 zone/interface IDs `%...`), U01 field/word-count validators (enforced both on write and on read), install-intent storage, atomic `ready`-gated commit, independent-connection commit reconciliation, deletion by exact `server_id` with permanent ID retirement, strict column-level projections (orchestrator, local agent, inspector, curator, confirmation card, public list/detail, transport-only credential query), and distinct error hierarchy (`ServerNotFoundError`, `DuplicateServerIPError`, `RetiredServerIdError`, `ServerValidationError`, `ServerDataCorruptionError`, `StorageUnavailableError`, `IntentMismatchError`).
  - `stackhand/app/journal.py` — ORM models (`JournalEventRow`, `ModelDispatchValidationRow`, `FeedbackRecordRow`), SQLite `ev` logical SLI view, and `JournalStore` covering all 16 U02 event kinds across `session` and `operation` scopes, transactional per-scope `seq`, independent per-session `public_seq`, `event_id` idempotency with canonical payload conflict detection, DB-level uniqueness constraints, fixed-width UTC timestamps, replay extraction (`extract_replay_tool_record`), public chat registry & read-only archive chronology, idempotent feedback by `(session_id, command_id)`, pre-serialization secret guard, and DB-unavailable graceful JSON fallback logging (`"Внутренняя ошибка, попробуйте снова"`).
  - `stackhand/app/examples.py` — Executable U-P1 contract examples (`python -m stackhand.app.examples`) for A-01, A-02, H-P2, I-3, E-F02/E-F03.
- **Rationale:** Keeps every contract boundary explicit, ensures `ssh_key` is physically excluded from all non-transport SQL queries (verified via `sqlalchemy.engine` SQL capture + `deferred_raiseload=True`), aligns `ts` and `ev` with `operations.md` SQL from Day 1, and lets U-P2 wire FastAPI routes directly onto `ServerRepository` and `JournalStore`.

## UD-002 · Public Cursor (`public_seq`) vs Technical Journal Sequence (`seq`)
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Every journal event receives a contiguous per-`(scope_kind, scope_id)` technical `seq` (1, 2, ...). Public events within a session (`status`, `question`, `card`, `message`, `closed`) additionally receive a contiguous per-session `public_seq` (1, 2, ...), assigned atomically in the same write transaction. Archive chronology (`events`) projects non-status public events (`question`, `card`, `message`) ordered by `public_seq` (preserving cursor gaps left by excluded transient `status` events), while `closed` is exposed both as snapshot `closed={"kind":"closed","reason":...}` and as the terminal SSE event at its `public_seq`.
- **Rationale:** Satisfies `docs/canon/contracts/session-api.md` and `docs/canon/contracts/journal.md` simultaneously and makes U-P2 SSE `after=N` / `Last-Event-ID` exact.

## UD-003 · Fixed-Width UTC Timestamps, Immutable Journal Events & SQLite `ev` View
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** All journal `ts` values must be timezone-aware on input and are stored normalized to UTC fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ`. Dispatcher parse verdicts recorded after `model.finished` are stored in an append-only linkage table `model_dispatch_validations` keyed by `(scope_kind, scope_id, model_call_id)` so `journal_events` stays strictly immutable. A SQLite `VIEW ev` merges `journal_events` with `model_dispatch_validations`, excludes `is_fixture = 1` instructional fixtures, and normalizes unknown attempt status to `NULL`, making the exact normative SQL in `docs/canon/design/operations.md` executable directly over `ev`.
- **Rationale:** Preserves append-only immutability for `event_id` idempotency while supporting both inline and post-reply dispatcher `format_valid` attachment and exact `operations.md` SLI SQL execution without migration in U-P3.

## UD-004 · Single Terminal Tool Outcome & Permanent `server_id` Retirement
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:**
  1. Enforce single terminal tool outcome in SQLite via a partial UNIQUE index on `(scope_kind, scope_id, COALESCE(run_id, ''), call_id) WHERE kind IN ('tool.finished', 'tool.rejected') AND call_id IS NOT NULL`.
  2. Keep `servers` table strictly for active committed records (`UNIQUE(conn_ip)`), and track every ever-allocated `server_id` in `allocated_server_ids` (append-only, never deleted on server removal) so deleted `server_id`s can never be reused while canonical IPs become free for fresh inspection/re-add after deletion.
- **Rationale:** Enforces both U-P1 invariants at the database constraint level.

## UD-005 · Dual Card Key Format Alignment with Group A (`CardFields`) & U03 Public API
- **Date:** 2026-12-10
- **Phase:** U-P1 (aligned directly with Senior A during `A-01`)
- **Decision:** `CardDraft` / `build_confirmation_card` accepts either hyphenated keys (`server-name`, `short-desc`, `tags`, `tags-short-desc` per `roles-context.md` / Group A `CardFields`) or snake_case keys (`server_name`, `short_desc`, `tags`, `tags_short_desc` per `session-api.md`), enforces all U01 bounds and tag coverage, and exposes explicit `.to_graph_dict()` (hyphenated) and `.to_public_dict()` (snake_case).
- **Rationale:** Eliminates adapter friction at the A↔U confirmation card boundary while preserving strict canonical naming on both sides.

# Group U — Technical & Contract Decisions

## UD-001 · Package Layout & Export Boundary for `stackhand.app` (U-P1)
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Organize `stackhand/app/` into clean cohesive submodules with stable public exports for downstream phases (U-P2..U-P7) and peer groups (A, H, I, E):
  - `stackhand/app/db.py` — SQLAlchemy 2.x engine/session factory (`hide_parameters=True`, SQLite foreign keys, `busy_timeout`, WAL mode for file-backed SQLite, `BEGIN IMMEDIATE` write-transaction helper, independent connection helper for reconciliation).
  - `stackhand/app/servers.py` — ORM models (`ServerRecord`, `InstallIntentRecord`, `RetiredServerIdRecord`), canonical IP normalizer (rejecting IPv6 zone/interface IDs `%...`), U01 field/word-count validators (enforced both on write and on read), install-intent storage, atomic `ready`-gated commit, independent-connection commit reconciliation, deletion by exact `server_id` with permanent ID retirement, strict column-level projections (orchestrator, local agent, inspector, curator, confirmation card, public list/detail, transport-only credential query), and distinct error hierarchy (`ServerNotFoundError`, `DuplicateServerIPError`, `ServerValidationError`, `ServerDataCorruptionError`, `StorageUnavailableError`, `CommitReconciliationError`).
  - `stackhand/app/journal.py` — ORM models (`JournalEventRecord`, `FeedbackRecord`, optional logical validation linkage) and `JournalStore` covering all 16 U02 event kinds across `session` and `operation` scopes, transactional per-scope `seq` allocation, independent per-session `public_seq` allocation for public SSE/archive events, `event_id` idempotency with canonical payload conflict detection, DB-level uniqueness for single terminal tool outcome (`tool.finished` / `tool.rejected` per `(scope_kind, scope_id, COALESCE(run_id, ''), call_id)`) and single `session.opened` / `session.closed`, fixed-width UTC `YYYY-MM-DDTHH:MM:SS.ffffffZ` timestamps (for U-P3 SQL comparisons), replay extraction (`extract_replay_tool_record`), public chat registry & read-only archive chronology projection, feedback recording with `(session_id, command_id)` idempotency & conflict detection, secret-scrubbing guard before serialization, and DB-unavailable graceful JSON fallback logging returning safe user message `"Внутренняя ошибка, попробуйте снова"`.
  - `stackhand/app/examples.py` — Executable U-P1 contract examples (two same-name servers with projections & canary key verification, journal write/read & replay fixture demonstration) for A-01, A-02, H-P2, I-3, E-F02/E-F03.
- **Rationale:** Keeps every contract boundary explicit, ensures `ssh_key` is physically excluded from all non-transport SQL queries (not merely filtered in Python), aligns `ts` format and `model.finished` payload with `docs/canon/design/operations.md` SQL from Day 1, and lets U-P2 wire FastAPI routes directly onto `ServerRepository` and `JournalStore` without rewrites.

## UD-002 · Public Cursor (`public_seq`) vs Technical Journal Sequence (`seq`)
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** Every journal event receives a contiguous per-`(scope_kind, scope_id)` technical `seq` (1, 2, ...). Public events within a session (`status`, `question`, `card`, `message`, `closed`) additionally receive a contiguous per-session `public_seq` (1, 2, ...), assigned in the same write transaction. Archive chronology (`events`) projects non-status public events (`question`, `card`, `message`) ordered by `public_seq` (preserving cursor gaps left by excluded transient `status` events), while `closed` is exposed both as snapshot `closed={"kind":"closed","reason":...}` and as the terminal SSE event at its `public_seq`.
- **Rationale:** Satisfies `docs/canon/contracts/session-api.md` ("Публичный курсор учитывает только публичные события сессии", "Из хронологии исключаются временные статусы, поэтому в `events` возможны пропуски номеров") and `docs/canon/contracts/journal.md` simultaneously, making U-P2 SSE `after=N` / `Last-Event-ID` trivial and exact.

## UD-003 · Fixed-Width UTC Timestamps & SQLite `json_extract` Alignment
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:** All journal `ts` values must be timezone-aware on input and are stored normalized to UTC fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ`. For `model.finished` payloads, `expected_tool` and `format_valid` are stored so SQLite `json_extract` yields exact `0`/`1` (or `NULL` when absent/unmeasured), matching the normative SLI SQL in `docs/canon/design/operations.md`.
- **Rationale:** Prevents subtle lexicographical timestamp bugs across timezone offsets and guarantees U-P3 SQL SLI queries run without schema migration.

## UD-004 · Single Terminal Tool Outcome & Permanent `server_id` Retirement
- **Date:** 2026-12-10
- **Phase:** U-P1
- **Decision:**
  1. Enforce single terminal tool outcome in SQLite via a partial UNIQUE index on `(scope_kind, scope_id, COALESCE(run_id, ''), call_id) WHERE kind IN ('tool.finished', 'tool.rejected')`.
  2. Keep `servers` table strictly for active committed records (`UNIQUE(conn_ip)`), and track every ever-allocated `server_id` in `allocated_server_ids` (populated on intent creation or direct commit, never deleted on server removal) so deleted `server_id`s can never be reused while canonical IPs become free for fresh inspection/re-add after deletion.
- **Rationale:** Enforces both U-P1 invariants at the database constraint level rather than relying solely on application checks.

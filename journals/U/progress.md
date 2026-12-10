# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest merged `main` synced:** `eb2e0c4` (includes `I-1` and `H-P1`)

## Current Phase
- **Phase:** `U-P1` (Server records, journal & public history — U01, U02, U05)
- **Status:** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `867e927c2fe7686541036a2f66322df6fba3f9cd` (feature commit `9fe6f34`, cleanly merged `main@eb2e0c4`)
- **Next Phase:** `U-P2` (Public API REST/SSE & background sessions — U03, U04) — ready to launch once Root merges `U-P1` and gives go-ahead (and `A-01` role wait/transition contract is available).

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Code commit (`group-U-code`):** `867e927` (impl `9fe6f34`, synced `main@eb2e0c4`)
- **Implemented modules:**
  - `stackhand/app/db.py` — SQLite/SQLAlchemy 2.x infrastructure (`hide_parameters=True`, WAL, `PRAGMA foreign_keys=ON`, `BEGIN IMMEDIATE`, independent `NullPool` reconciliation sessions, fixed-width UTC timestamp normalization).
  - `stackhand/app/servers.py` — `ServerRepository`, `ServerFormInput`, `CardDraft` (dual snake_case U03 / hyphenated A02 `CardFields`), `TransportCredentials` (redacted), install intents, `ready`-gated atomic commit, independent-connection reconciliation, permanent `server_id` retirement ledger, strict column-level SQL projections, write+read validation, distinct error hierarchy (`ServerNotFoundError`, `ServerDataCorruptionError`, `StorageUnavailableError`).
  - `stackhand/app/journal.py` — `JournalStore`, all 16 U02 event kinds across `session`/`operation` scopes, transactional `seq` & `public_seq`, idempotent `event_id` with conflict rejection, DB-level partial unique indexes (single terminal tool outcome across `tool.finished`/`tool.rejected`, single `session.opened`/`session.closed`), `ModelDispatchValidationRow` + SQLite `ev` view matching `operations.md` `SLI_SQL_QUERY`, replay extraction (`extract_replay_tool_record`), public chat registry & archive chronology, idempotent feedback by `command_id`, secret guard, and DB-unavailable JSON fallback logger (`"Внутренняя ошибка, попробуйте снова"`).
  - `stackhand/app/examples.py` — Runnable contract examples (`python -m stackhand.app.examples`) for sibling groups.
  - `stackhand/app/__init__.py` — Clean re-exports.
- **Verified checks:** ALL 12 checks `U-P1-T01` .. `U-P1-T12` PASS (`pytests/app`: 19 passed; full `pytests/`: 104 passed across Groups I, H, U; `ruff check`: clean; `mypy`: clean across 9 files; `python -m stackhand.app.examples`: PASS; live wire round-trip vs merged Group H `stackhand/handles/results.py` `Observation.wire()`/`HandleError.wire()`: PASS).
- **Deferred checks (synthetic/fixture inputs in U-P1):** Live A02 context assembly, live H04/H13/H14 SSH & installer receipts, live I08 `run_turn` telemetry, live OTel→Phoenix spans, and live E-F03 replay runner — tracked in `journals/U/plan-notes.md` with explicit revisit triggers through `U-P7`.

## Phase Roadmap & Status
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | Complete (pending Root merge) | `867e927` | *(this commit)* | All 12 checks T01–T12 green; 104/104 full `pytests/`; ruff+mypy clean |
| U-P2 | U03, U04 | Pending | — | — | FastAPI REST/SSE, background sessions, OpenAPI → TS types |
| U-P3 | U12, U13, U14 | Pending | — | — | Client/stand envs, OTel→Phoenix, SLI SQL, replay export |
| U-P4 | U06, U07 | Pending | — | — | React workspace chat, server list/detail & add form |
| U-P5 | U08, U09 | Pending | — | — | Card consent, single-run install & DB commit/reconcile |
| U-P6 | U10, U11 | Pending | — | — | Server deletion, re-add, all §2.2 public outcomes |
| U-P7 | U15 | Pending | — | — | Full end-to-end acceptance & operator guide |

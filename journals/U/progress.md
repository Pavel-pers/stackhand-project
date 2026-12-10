# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `84b2c21` (includes `I-1`, `H-P1`, `U-P1`, `A-01`, `H-P2`, and `frontend/` TS toolchain)

## Current Phase
- **Phase:** `U-P2` (Public REST/SSE API, background LangGraph sessions & OpenAPI→TS client types — U03, U04)
- **Status:** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `64e55691921c8565e0ad1a623b58a08f0e183108` (`64e5569`, merged `main@f10af22`; zero code diff to `84b2c21`)
- **Next Phase:** `U-P3` (Two environments, OTel→Phoenix, SLI SQL & replay export — U12, U13, U14) — ready to launch once Root merges `U-P2` and gives go-ahead.

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Merged on `main`:** `4f3fd0e` (code `867e927`, docs `5eb067b`; 151/151 repo tests green).
- **Delivered:** `stackhand/app/db.py`, `servers.py`, `journal.py`, `examples.py`, `__init__.py`; all 12 checks `U-P1-T01`..`T12` PASS; live wire round-trip vs `H-P1` PASS.

### Phase `U-P2` — Public REST/SSE API, Background Sessions & OpenAPI→TS Client Types (`U03`, `U04`)
- **Code commit (`group-U-code`):** `64e5569` (merged `main@f10af22`)
- **Delivered:**
  - `stackhand/app/schemas.py` — Strict Pydantic v2 OpenAPI schemas (`extra="forbid"`, single-sourced `CloseReason`/`GraphMode`/`WaitKind` from `stackhand.agents.types`, U01 validators from `servers.py`, all 4 server read/error schemas, discriminated `SessionInputPayload` & `PublicEventData`).
  - `stackhand/app/graph_adapter.py` — Real LangGraph `LangGraphSessionRunner` (`StateGraph` + `InMemorySaver` + `interrupt()`/`Command(resume=...)` with post-confirm dedicated install node), injectable H protocols (`PreflightChecker`, `ToolkitInstaller`, `ServerRemover`), and scripted `work`/`add` LangGraph factories for tests.
  - `stackhand/app/sessions.py` — Single-active-session `SessionManager` with `asyncio.Lock` atomic transitions, process-wide `create` & session-scoped `input` `command_id` idempotency (preserved post-close), `stackhand.agents.roles.allowed_inputs_for_wait` validation, atomic `wait_id` consumption, protected install phase (`can_stop=false`), clean `stopped`/`new_chat`/`deny` closure, gap-free SSE pub/sub, and DB-unavailable fallback delivery.
  - `stackhand/app/api.py` — FastAPI `create_app(...)` wiring all 10 REST/SSE endpoints, `Cache-Control: no-store` on server GETs across 200/404/500, secret-stripping `RequestValidationError` handler, and real streaming `text/event-stream` with `Last-Event-ID` priority over `after`.
  - `stackhand/app/openapi_export.py` — Deterministic OpenAPI export & protocol examples for sibling groups (`A-03..A-06`).
  - `frontend/` artifacts — `frontend/openapi.json`, `frontend/tsconfig.json`, `frontend/src/api/generated.ts`, `frontend/src/api/types.ts` (incl. `encodeServerIdPath`, `isProtectedInstallSnapshot`, `parsePublicEventData`), `frontend/src/api/typecheck_client.ts` (`package.json` & `package-lock.json` untouched).
- **Verified checks:** ALL 16 checks `U-P2-T01` .. `U-P2-T16` PASS (`pytests/app`: 37/37 passed; full `pytests/`: 287/287 passed across Groups I, H, A, U; `ruff check`: clean; `mypy`: 0 issues across 18 source files; `openapi-typescript 7.13.0` + `tsc --noEmit`: 0 errors; live `uvicorn` TCP streaming SSE & `GET /servers/A%2B%D0%B1%3F%23`: PASS).
- **Deferred checks:** Real A-03..A-06 LangGraph agents, real H04 preflight (`U-P4`), real H13 install (`U-P5`), real H14 removal (`U-P6`), and stand-scale long-lived SSE disconnect & real process-kill durability (`U-P7`) — tracked in `journals/U/plan-notes.md`.

## Phase Roadmap & Status
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | Merged on `main@4f3fd0e`; all T01–T12 PASS |
| U-P2 | U03, U04 | Complete (pending Root merge) | `64e5569` | *(this commit)* | All T01–T16 PASS; 287/287 full `pytests/`; ruff+mypy+tsc clean |
| U-P3 | U12, U13, U14 | Pending | — | — | Client/stand envs, OTel→Phoenix, SLI SQL, replay export |
| U-P4 | U06, U07 | Pending | — | — | React workspace chat, server list/detail & add form (+ real H04 preflight) |
| U-P5 | U08, U09 | Pending | — | — | Card consent, single-run install & DB commit/reconcile (+ real H13) |
| U-P6 | U10, U11 | Pending | — | — | Server deletion, re-add, all §2.2 public outcomes (+ real H14) |
| U-P7 | U15 | Pending | — | — | Full end-to-end acceptance & operator guide |

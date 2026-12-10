# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `11fd6ea` (includes `I-1..I-6 Part 1`, `H-P1..H-P3`, `U-P1..U-P5`, `A-01..A-05`, `E-F01..E-F04`, `RD-005`, `RD-006`)

## Current Phase
- **Phase:** `U-P6` (Server deletion & re-add `U10` + All §2.2 public outcomes & outage resilience `U11`)
- **Status:** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `e8e31d01dc39baa7bf1b8e2cbed0ae7b27c9fd1f` (`e8e31d0`, direct fast-forward on `main@11fd6ea`)
- **Next Phase:** `U-P7` (`U15` end-to-end acceptance of both engineer paths, closing all deferred stand checks, & operator/pilot runbook) — ready once Root merges `U-P6` and upstream `A-06`/`A-07` & `H-P5`/`H-P6`/`H-P7` land.

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Merged on `main`:** `4f3fd0e` (code `867e927`, docs `5eb067b`; 151/151 repo tests green).

### Phase `U-P2` — Public REST/SSE API, Background Sessions & OpenAPI→TS Client Types (`U03`, `U04`)
- **Merged on `main`:** `dc498df` (code `64e5569`, docs `ec07aae`; 287/287 repo tests green).

### Phase `U-P3` — Two Environments, OTel→Phoenix Telemetry, SLI/Resource Metrics & Offline Replay (`U12`, `U13`, `U14`)
- **Merged on `main`:** `de44c12` (code `0c3d11d`, docs `0f32388`; 414/414 repo tests green; live Phoenix + `I-5` 12/12 live attempts + `I-6` Part 1 bit-for-bit R-7/GPU-cost parity verified!).

### Phase `U-P4` — React/TS/Vite Workspace Chat, Servers, Add Form & Real `H04` Preflight (`U06`, `U07`)
- **Merged on `main`:** `4c7c1b8` (code `fdb92d2`, docs `ee50509`; 473/473 pytest + 13/13 Vitest).

### Phase `U-P5` — Card Consent UI (`U08`) & Atomic Install/Commit/Reconciliation (`U09`)
- **Merged on `main`:** `8d5f9e1` (code `0d8da7a`, docs `fa18ab4`; 587/587 pytest + 21/21 Vitest).

### Phase `U-P6` — Server Deletion, Re-Add (`U10`) & Complete §2.2 Public Outcomes (`U11`)
- **Code commit (`group-U-code`):** `e8e31d0` (direct fast-forward on `main@11fd6ea`)
- **Delivered:**
  - `stackhand/app/removal.py` — `ServerDeletionService` (per-`server_id` concurrency lock preventing duplicate uninstalls, RD-005 `60 s` `uninstall_timeout_s`, supported-tags pass-through, clean/unreachable/partial/timeout warning normalization, guaranteed SQLite deletion & permanent ID retirement, `server.deleted` operation-scoped journal event + secret-free JSON fallback), `DeleteServerOutcome`, `UNREACHABLE_DELETE_WARNING`, `build_delete_warning`.
  - Backend resilience & safeguards: wired `AppServices.deletion` & storage error 500 handlers in `api.py`; hardened `sessions.py` (`_close_session_internal_error_locked`, SQLite-outage handling before request processing with zero LLM/delegate calls and zero-restart recovery!); added `ServerRepository.is_server_id_retired` & guarded `InstallCommitCoordinator.compensate_install` refusing compensation on retired IDs / foreign IP; extended `JournalStore.record_server_deleted` & `.fallback_logger`.
  - Frontend `U10`/`U11` polish (`store.tsx`, `ServerListView.tsx`, `ChatSessionView.tsx`): synchronous `isDeletingServerRef` double-click guard, focus restoration on modal cancel (`Нет`/`Escape`/backdrop) to exact tile's `"Удалить"` button, post-delete focus to next/prev tile or `"Добавить сервер"` on empty list, monotonic 8.5 s `.registry-warning` timer + next-list-action dismissal, and single closing-message rendering across all 12 close reasons.
- **Verified checks:**
  - ALL 18 checks `U-P6-T01` .. `U-P6-T18` PASS (exercising real merged `A-03`/`A-04` `build_work_graph` + `local_agent`, real `A-05` `build_add_graph`, real `I-4` `ScriptedAttemptClient`/`TurnRunner`/`SessionCallBudget` + Qwen3.8 GGUF `ContextBudgetGate`, real `H04PreflightChecker`/`HandleExecutor` over `FixtureHost` AsyncSSH, real `InstallCommitCoordinator` & `ServerDeletionService`!):
    - `pytest pytests/app -v`: **101 passed**
    - Full repo `pytest -q`: **648 passed** (0 failed, 0 skipped)
    - `npm run build` (`tsc -b && vite build`): 0 errors (377ms); `tsc --noEmit`: 0 errors; `npm test` (`vitest run`): **28 passed (28)** across 4 files
    - `ruff check stackhand/app pytests/app`: clean; `mypy stackhand/app pytests/app`: 0 issues across 33 files; `python -m stackhand.app.examples`: OK.
- **Deferred checks:** Live DO stand VM inventory audit for `H14` (`T02`/`T03`/`T06`), live `H13`/`A-06` add+install+re-add (`T06`/`T11`/`T12`), and live Type-A Telegraf log-reader handles (`T07`/`T08`) explicitly tracked for `U-P7` once `H-P5`/`H-P6` & `A-06` merge.

## Phase Roadmap & Status
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | Merged `main@4f3fd0e`; all T01–T12 PASS |
| U-P2 | U03, U04 | **Merged** | `64e5569` | `ec07aae` | Merged `main@dc498df`; all T01–T16 PASS |
| U-P3 | U12, U13, U14 | **Merged** | `0c3d11d` | `0f32388` | Merged `main@de44c12`; T01–T11 + live Phoenix smoke PASS |
| U-P4 | U06, U07 | **Merged** | `fdb92d2` | `ee50509` | Merged `main@4c7c1b8`; T01–T13 PASS |
| U-P5 | U08, U09 | **Merged** | `0d8da7a` | `fa18ab4` | Merged `main@8d5f9e1`; T01–T14 + T15 sim PASS |
| U-P6 | U10, U11 | Complete (pending Root merge) | `e8e31d0` | *(this commit)* | All T01–T18 PASS; 648/648 pytest, 28/28 Vitest, `vite build`+ruff+mypy clean |
| U-P7 | U15 | Pending (`A-06`/`A-07`, `H-P5`/`H-P6`/`H-P7`, `E-F05`/`E-F06`) | — | — | Full end-to-end stand acceptance & operator guide |

# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `ad923dd` (includes `I-1..I-5`, `H-P1..H-P3`, `U-P1..U-P4`, `A-01..A-04`, `E-F01..E-F04`, `RD-005` & `RD-006`)

## Current Phase
- **Phase:** `U-P5` (Card consent UI `U08` & atomic install/ready-verification/commit/reconciliation/compensation `U09`)
- **Status:** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `0d8da7a6902f0ad43fdee9046ab29397a1888787` (`0d8da7a`, direct fast-forward on `main@ad923dd`)
- **Next Phase:** `U-P6` (Server deletion, re-add & full §2.2 public outcomes — `U10`, `U11`) — ready to start once Root merges `U-P5` and gives go-ahead.

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Merged on `main`:** `4f3fd0e` (code `867e927`, docs `5eb067b`; 151/151 repo tests green).

### Phase `U-P2` — Public REST/SSE API, Background Sessions & OpenAPI→TS Client Types (`U03`, `U04`)
- **Merged on `main`:** `dc498df` (code `64e5569`, docs `ec07aae`; 287/287 repo tests green).

### Phase `U-P3` — Two Environments, OTel→Phoenix Telemetry, SLI/Resource Metrics & Offline Replay (`U12`, `U13`, `U14`)
- **Merged on `main`:** `de44c12` (code `0c3d11d`, docs `0f32388`; 414/414 repo tests green; live L40 Phoenix OTLP smoke verified, plus `I-5` confirmed 12/12 live L40 Ollama model attempts indexed in Phoenix via `build_stand_config` + `TelemetryRecorder` + `JournalStore`!).

### Phase `U-P4` — React/TS/Vite Workspace Chat, Servers, Add Form & Real `H04` Preflight (`U06`, `U07`)
- **Merged on `main`:** `4c7c1b8` (code `fdb92d2`, docs `ee50509`; 473/473 repo pytest + 13/13 Vitest + `vite build` 0 errors; `A-04` closed 15/16 delegate `DC-A03-03` directly through our `LangGraphSessionRunner(recursion_limit=1000)`!).

### Phase `U-P5` — Card Consent UI (`U08`) & Atomic Install/Commit/Reconciliation (`U09`)
- **Code commit (`group-U-code`):** `0d8da7a` (direct fast-forward on `main@ad923dd`)
- **Delivered:**
  - `stackhand/app/install.py` — `InstallCommitCoordinator` (`execute_confirmed_install`, `reconcile_interrupted_intent`), strict `validate_install_receipt` (enforcing every `toolkit-lifecycle.md` evidence rule: `operation_id`/`server_id`, `new_write is True`, tz-aware `observed`, `profile/src/kind/v` + `site`/`target`/`input`, `residual`/`failure_step`), `RequiredSourceSpec`, `InstallManifestSpec`, `RightsRechecker` + real `H04RightsRechecker` (wrapping `HostReader.recheck_install_rights`), `ReconcilableToolkitInstaller`, `CompensationReceipt`, `UnsettledCommitTransactionError`, and authoritative **RD-005** defaults `DEFAULT_INSTALL_TIMEOUT_S = 120.0`, `DEFAULT_ROLLBACK_TIMEOUT_S = 60.0`, `DEFAULT_UNINSTALL_TIMEOUT_S = 60.0`.
  - Targeted backend updates in `servers.py` (`conn_ip` fallback in `reconcile_commit`), `journal.py` (`close_session=False` option on `record_system_error_safe`), `graph_adapter.py` (scripted `add` graph integrated with `InstallCommitCoordinator` for S04/S06/S07), `sessions.py` (`add.step` logging for `card_shown` & `card_decision`), and `__init__.py` re-exports.
  - `frontend/src/components/CardReviewPanel.tsx` + updates to `ChatSessionView.tsx`, `sessionModel.ts`, `store.tsx`, `stackhand.css` — full interactive `Карточка сервера` (`Редакция N из 3`, dynamic `Подтвердить`/`Отправить возражение` toggle on `Возражение к карточке`, separate `Отказаться` ignoring draft, exact rev-3 warning, compact prior revisions with objection quotes, `(sessionId, waitId)` draft isolation, atomic protected install lock, `"Чат закрыт. Сервер не добавлен"` on `last_card`, background `added` server-list refresh, and read-only add archive).
- **Verified checks:**
  - ALL 14 local checks `U-P5-T01` .. `U-P5-T14` PASS + `U-P5-T15` local contract simulation PASS:
    - `pytest pytests/app -v`: **70 passed** (including real `H04RightsRechecker` over `FixtureHost` AsyncSSH, real file-backed SQLite independent-connection reconciliation, concurrent duplicate `confirm`, and process restart recovery).
    - Full repo `pytest`: **587 passed** (0 failed, 0 skipped).
    - `npm run build` (`tsc -b && vite build`): 0 errors (381ms); `tsc --noEmit`: 0 errors; `npm test` (`vitest run`): **21 passed (21)** across 3 files (`shell_and_chat`, `servers_and_add`, `card_and_install`).
    - `ruff check stackhand/app pytests/app`: clean; `mypy stackhand/app pytests/app`: 0 issues across 30 files.
- **Deferred checks:** Live E07 VM execution of `U-P5-T15` with real `H-P6` (`H13`/`H14`) & `A-06` (`A12`) deferred cleanly to `U-P7`.

## Phase Roadmap & Status
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | Merged `main@4f3fd0e`; all T01–T12 PASS |
| U-P2 | U03, U04 | **Merged** | `64e5569` | `ec07aae` | Merged `main@dc498df`; all T01–T16 PASS |
| U-P3 | U12, U13, U14 | **Merged** | `0c3d11d` | `0f32388` | Merged `main@de44c12`; T01–T11 + live Phoenix smoke PASS |
| U-P4 | U06, U07 | **Merged** | `fdb92d2` | `ee50509` | Merged `main@4c7c1b8`; T01–T13 PASS; 473 pytest + 13 Vitest |
| U-P5 | U08, U09 | Complete (pending Root merge) | `0d8da7a` | *(this commit)* | T01–T14 + T15 sim PASS; 587/587 pytest, 21/21 Vitest, `vite build`+ruff+mypy clean |
| U-P6 | U10, U11 | Pending | — | — | Server deletion, re-add, all §2.2 public outcomes (+ real H14 when merged) |
| U-P7 | U15 | Pending | — | — | Full end-to-end acceptance & operator guide |

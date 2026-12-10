# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `f58b031` (CP1 pushed to `origin/main`, includes `I-1..I-4`, `H-P1..H-P2`, `U-P1..U-P3`, `A-01..A-03`, `E-F01..E-F03`)

## Current Phase
- **Phase:** `U-P4` (React/TS/Vite workspace chat `U06`, server list/detail & add form wired to real `H04` preflight `U07`)
- **Status:** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `fdb92d2d8cca5014dc7795995931e204c1897ce1` (`fdb92d2`, direct fast-forward on `main@f58b031`)
- **Next Phase:** `U-P5` (Card consent UI, single-run installation & atomic commit/reconciliation — `U08`, `U09`) — awaiting Root merge & dependency check on `A-05` / `H-P6` (`H13`) / `H05` timeout decision.

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Merged on `main`:** `4f3fd0e` (code `867e927`, docs `5eb067b`; 151/151 repo tests green).

### Phase `U-P2` — Public REST/SSE API, Background Sessions & OpenAPI→TS Client Types (`U03`, `U04`)
- **Merged on `main`:** `dc498df` (code `64e5569`, docs `ec07aae`; 287/287 repo tests green, `tsc --noEmit` 0 errors).

### Phase `U-P3` — Two Environments, OTel→Phoenix Telemetry, SLI/Resource Metrics & Offline Replay (`U12`, `U13`, `U14`)
- **Merged on `main`:** `de44c12` (code `0c3d11d`, docs `0f32388`; 414/414 repo tests green; live L40 Phoenix OTLP smoke verified `trace_id=a2913f9724b842af7307753f4c23dc86`).

### Phase `U-P4` — React/TS/Vite Workspace Chat, Servers, Add Form & Real `H04` Preflight (`U06`, `U07`)
- **Code commit (`group-U-code`):** `fdb92d2` (direct on `main@f58b031`)
- **Delivered:**
  - `stackhand/app/preflight.py` — `H04PreflightChecker` wrapping real merged `stackhand.handles.ssh` (`Connection`, `HostReader.preflight`, `ProfileInstallPolicies`, `TransportFailure`) with default minimum `host`/`web`/`docker` policies, canonical 5 s retry default, safe Russian 422 mapping, and strict SSH-key scrubbing.
  - `stackhand/app/graph_adapter.py` — Added configurable `recursion_limit: int = 1000` to `LangGraphSessionRunner.__init__` (passed to `ainvoke` in both `start()` and `resume()`, requested by Senior A for `A-04`/`A-05`/`A-07` multi-delegate & 40-read inspection runs!).
  - `frontend/` — Full production React 19 + TypeScript + Vite 6 client faithfully porting `docs/mockups/Stackhand-S00..S07.html` (CSS tokens, responsive drawer & breakpoints, focus traps, Russian UX, `.sh-foot` local LLM + journal notice, zero demo chrome):
    - `vite.config.ts`, `index.html`, `src/styles/stackhand.css`, `src/api/client.ts`, `src/utils/{ip,commandId,focusTrap}.ts`, `src/state/{sessionModel,store}.tsx`, `src/components/{Icons,Sidebar,TopBar,NewChatView,ChatHistoryView,QuestionCard,FeedbackControl,ChatSessionView,ServerListView,ServerDetailView,AddServerFormView}.tsx`, `src/{App,main}.tsx`.
- **Verified checks:**
  - ALL 13 checks `U-P4-T01` .. `U-P4-T13` PASS:
    - `npm run build` (`tsc -b && vite build`): 0 errors (`dist/index.html`, `dist/assets/*.css`, `dist/assets/*.js`), served live from `create_app(..., static_dir=frontend/dist)` on `127.0.0.1` alongside REST & SSE (closing our `U-P3` static build check!).
    - `npm test` (`vitest run`): **13 passed (13)** across `shell_and_chat.test.tsx` & `servers_and_add.test.tsx`.
    - `tsc --noEmit`: 0 errors.
    - `pytest pytests/app -v`: **55 passed** (including real loopback `AsyncSSH` `H04` preflight `U-P4-T10`/`T11`, real compiled `A-03` `build_work_graph` + `I-4` `ScriptedAttemptClient` + `H-P2` `HandleExecutor`/`host.now_resources` `U-P4-T13`, and `LangGraphSessionRunner.recursion_limit` >32 supersteps!).
    - Full repo `pytest`: **473 passed, 5 warnings** (0 regressions).
    - `ruff check stackhand/app pytests/app`: clean; `mypy stackhand/app pytests/app`: 0 issues across 28 files.
- **Deferred checks:** Live DO VM `U-P4-T10` (`DC-U-P4-T10-VM`) and live Ollama + full `A-04` stand `U-P4-T13` (`DC-U-P4-T13-LIVE`) tracked in `journals/U/plan-notes.md` for `U-P5`/`U-P7`.

## Phase Roadmap & Status
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | Merged `main@4f3fd0e`; all T01–T12 PASS |
| U-P2 | U03, U04 | **Merged** | `64e5569` | `ec07aae` | Merged `main@dc498df`; all T01–T16 PASS |
| U-P3 | U12, U13, U14 | **Merged** | `0c3d11d` | `0f32388` | Merged `main@de44c12`; T01–T11 + live Phoenix smoke PASS |
| U-P4 | U06, U07 | Complete (pending Root merge) | `fdb92d2` | *(this commit)* | All T01–T13 PASS; 473/473 pytest, 13/13 Vitest, `vite build` + ruff + mypy clean |
| U-P5 | U08, U09 | Pending | — | — | Card consent UI, single-run install & DB commit/reconcile (+ real H13 / A-05) |
| U-P6 | U10, U11 | Pending | — | — | Server deletion, re-add, all §2.2 public outcomes (+ real H14) |
| U-P7 | U15 | Pending | — | — | Full end-to-end acceptance & operator guide |

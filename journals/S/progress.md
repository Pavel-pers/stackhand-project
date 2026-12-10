# Group S — Progress Log

## Status
- **Initialized:** 2026-12-10
- **Group Plan:** `docs/plans/S/README.md` (`S-P1`..`S-P4`, validated by 3 independent review passes)
- **Active Phase:** `S-P3` completed (awaiting Root merge to `main`, visual/UX Chromium checkpoint `CP-S2`, and go-ahead for `S-P4`)
- **Last Synced `main`:** `6994921` (includes `S-P1`, `S-P2`, `CP-S1` PASS 40/40, `H-P11`, `.gitignore` for `frontend-sandbox/`)

## Phase History

### `S-P1` — Contract, 36-Handle Matrix, Stand Presets & API Skeleton (`S01`–`S03`)
- **Status:** Completed & merged to `main` (`f8707ca` / `da768d0`).
- **Highlights:** `stackhand/sandbox/{models,matrix,presets,status,jobs,api,openapi_export,__main__}.py`, 36-handle matrix, 4-stand presets (`M`/`I`/`K`/`K-20`), OpenAPI & strict-TS contract.

### `S-P2` — Batched SSH Mutators, 17 Type-A History Builder & Stackhand Sync (`S04`–`S06`)
- **Status:** Completed, merged to `main` (`345826d`), and **Root `CP-S1` PASSED 40/40 live across all 5 stand VPSes** (`6994921`, `wg-stand` 5/5 intact, `restore_stand_i` 6.0s).

### `S-P3` — Standalone Sandbox Web SPA (`frontend-sandbox/`, `S07`–`S09`)
- **Status:** Completed & verified, submitted to Root for merge & Chromium `CP-S2`.
- **Branches & Commits:**
  - `group-S-code`: `f051d7b` (28 files: standalone React 19 + TypeScript + Vite 6 + Vitest SPA in `frontend-sandbox/` + `pytests/sandbox/test_built_spa.py`; zero edits to `frontend/`, `stackhand/sandbox/`, or sibling packages; `node_modules/` and `dist/` properly gitignored)
  - `group-S-docs`: updated in this phase commit
- **Implemented:**
  - `frontend-sandbox/` scaffolding (`package.json`, `package-lock.json`, `tsconfig.json`, `vite.config.ts`, `index.html` with inline SVG favicon -> 0 404/console errors, `styles/sandbox.css` with distinct slate/indigo control-plane identity and responsive `1440×900` & `1024×768` layout with zero horizontal overflow).
  - `src/api/client.ts` & `src/utils/sandbox.ts`: strictly typed client against `src/api/types.ts` (`SANDBOX_API_ROUTES`), `SandboxApiError`, SSE `subscribeJobEvents` with automatic polling fallback, `Europe/Moscow` MSK time formatting, live U01 word-count validation & automatic tag sync (protecting `host`), relative time formatting, dirty diff helpers.
  - `src/components/SandboxHeader.tsx`: «Stackhand Sandbox» branding, `/api/status` live pills (`eval готов`, `идёт установка`, `client — сброс недоступен`, `offline — SQLite fallback`, Ollama `/api/ps`+`/api/tags`, boolean-only key check), stand switcher (`M`/`I`/`K`/`K-20`), `public`/`stand_wg` toggle, link to `:8000`.
  - `src/components/LiveServerTile.tsx` & `DbOnlyServerList.tsx`: two-tier layout (live VPS tiles + virtual `stand_wg` targets on top; compact collapsible `db_only` list below with search & `K-20` `4/15/16/20` cafe-count bar; `clean-probe` absent everywhere).
  - `src/components/ServerConfigDrawer.tsx` & `drawer/{PassportPresenceSection,LiveStateTab,HistoryStateTab}.tsx`: accessible slide-over dialog; Presence toggle + U01 passport editor with auto-synced tag descriptions / secret-free `eval-seed` onboarding cheat-sheet + 1-click `absent` button; Live & History tabs grouped by tag (`В паспорте` vs `Для осмотра / расхождение с паспортом`), Group H handle chips from `/api/handles-matrix`, disabled unavailable capabilities + `read_only_host_fact` annotations, all 6 `LoggerMode` values, `sync_backup_path_with_passport`, and relative offsets (*«за N ч до применения»*).
  - `src/components/ApplyProgressPanel.tsx` & `App.tsx`: `GET /api/state` restore surviving `F5`, cross-stand divergence banner, «Изменён» dirty badges, sticky action bar («Применить состояние», «Отменить правки» -> applied state, «Сбросить к дефолтам стенда»), SSE progress + polling fallback, draft-preserving 409/422/partial-failure error banners, post-Apply MSK banner with `:8000` link and `F5` reminder.
- **Verified Checks (`S-P3-T01..S-P3-T08`):**
  - `frontend-sandbox`: `./node_modules/.bin/tsc --noEmit` -> PASS (0 errors)
  - `frontend-sandbox`: `npm run build` -> PASS (`dist/index.html` + CSS/JS assets)
  - `frontend-sandbox`: `npm test -- --run` -> PASS (**7 test files, 14 tests passed**, `S-P3-T01..T07`)
  - `.venv/bin/ruff check stackhand/sandbox pytests/sandbox` -> PASS (`All checks passed!`)
  - `.venv/bin/mypy --follow-imports=silent stackhand/sandbox` -> PASS (`Success: no issues found in 15 source files`)
  - `.venv/bin/pytest -q pytests/sandbox` -> PASS (**74 passed**, including real built-SPA test `pytests/sandbox/test_built_spa.py` verified `1 passed` with `-v` and safely guarded with `pytest.skip` for sibling worktrees lacking a built `dist/`)
- **Deferred Checks (tracked in `plan-notes.md`):**
  - Live headless Chromium visual/UX inspection at `1440×900` & `1024×768` -> Root checkpoint `CP-S2` immediately after merge (`cd frontend-sandbox && npm ci && npm run build`).
  - `CP-S2` polish + 1-click presets (`GET /api/presets`) + Stand I reset button + `SANDBOX.md` -> `S-P4` + Root `CP-S3`.
- **Phase Coder Hygiene:** `Phase S-P3 Coder` retired/killed after verification.

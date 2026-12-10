# Group S — Progress Log

## Status
- **Initialized:** 2026-12-10
- **Group Plan:** `docs/plans/S/README.md` (`S-P1`..`S-P4` — ALL 4 PHASES COMPLETED!)
- **Active Phase:** `S-P4` completed & verified (awaiting Root merge to `main` and final live two-tab E2E checkpoint `CP-S3`)
- **Last Synced `main`:** `da1dd2d`

## Phase History

### `S-P1` — Contract, 36-Handle Matrix, Stand Presets & API Skeleton (`S01`–`S03`)
- **Status:** Completed & merged to `main` (`f8707ca` / `da768d0`).

### `S-P2` — Batched SSH Mutators, 17 Type-A History Builder & Stackhand Sync (`S04`–`S06`)
- **Status:** Completed, merged to `main` (`345826d`), and **Root `CP-S1` PASSED 40/40 live across all 5 stand VPSes** (`6994921`, `wg-stand` 5/5 intact, `restore_stand_i` 6.0s).

### `S-P3` — Standalone Sandbox Web SPA (`frontend-sandbox/`, `S07`–`S09`)
- **Status:** Completed, merged to `main` (`4330be9` / `4875656`), and **Root `CP-S2` Chromium Audit completed** (`da1dd2d`: 0 console/404 errors, 0 horizontal overflow at `1440×900` & `1024×768`, 0 secret leaks, 6 concrete UX findings handed off to `S-P4`).

### `S-P4` — `CP-S2` UX Fixes, 1-Click Incident & Demo Presets, Stand I Restore Dialog & `SANDBOX.md` (`S10`–`S12`)
- **Status:** Completed & verified, submitted to Root for merge & final live **`CP-S3`**.
- **Branches & Commits:**
  - `group-S-code`: `74b6326` (30 files: 7 new, 23 modified, strictly within `stackhand/sandbox/`, `frontend-sandbox/`, `pytests/sandbox/`)
  - `group-S-docs`: updated in this phase commit
- **Implemented:**
  - **All 6 `CP-S2` UX findings closed (`S10`):**
    - `CP-S2-F1`: `.sb-action-bar` switched from `position: fixed` to `position: sticky; bottom: 0` inside `.sb-app.sb-shell` flex column (`min-height: 100vh`, `<main>` `flex: 1`) — zero slicing over tiles/logs.
    - `CP-S2-F2`: Entire `LiveServerTile` card and `DbOnlyServerList` row clickable (`role="button"`, `tabIndex={0}`, `Enter`/`Space`, hover lift, `stopPropagation()` on inner `"Настроить"`).
    - `CP-S2-F3`: `ApplyProgressPanel` auto-collapses step log on `status === "completed"` into a 1-line toggle bar while keeping `pending`/`running`/`failed` expanded.
    - `CP-S2-F4`: Clean Russian host role labels (`getRussianHostRole`) across tile footers & drawer subtitles.
    - `CP-S2-F5`: Honest live load badge (`"Нагрузка: штатно"` muted when `load_worker_enabled == false`, `"Воркер: CPU X% · RAM Y%"` highlighted when `true`).
    - `CP-S2-F6`: Proper Russian pluralization (`pluralizeRu`, `formatRecordsCountRu`, `formatModifiedHostsRu`) and fixed `32×32` `aria-label="Обновить статус"` refresh icon button.
  - **1-Click Incident & Demo Presets (`S11`):**
    - Backend: `PresetCategory`, `ServerIncidentPreset`, `StandDemoPreset`, `PresetsCatalogResponse`, `build_presets_catalog` (8 capability-scoped server presets + 4 validated `Stand M` demo scenarios), `GET /api/presets?connection_mode=public|stand_wg`, regenerated OpenAPI & strict-TS contract (`frontend-sandbox/src/api/{openapi.json,types.ts}`).
    - Frontend: `DemoScenariosStrip` above Tier-1 tiles + capability-filtered «Быстрые пресеты сервера» inside `ServerConfigDrawer` (`gw-01` gets 0 web/docker/1c presets); strictly draft-only (0 auto-calls to `/api/apply`).
  - **Safe Stand I Restore Dialog (`S11`):**
    - `RestoreStandIDialog` (`role="alertdialog" aria-modal="true"`) from sticky action bar: Cancel/Escape makes 0 API calls; Confirm calls `POST /api/restore-stand-i` -> SSE progress -> refreshes state to `applied_stand="I"`.
  - **Operator Guide & Zero-Leak Hygiene (`S12`):**
    - `stackhand/sandbox/SANDBOX.md` practical Russian guide.
    - Scrubbed all real public IPs from `models.py` (`DEFAULT_BASTION_IPS` keeps RFC1918 statically while `topology.json` loads public IP dynamically) and test fixtures (RFC 5737 `203.0.113.11..15`), verified by automated `test_zero_leak_hygiene_across_group_s_sources`.
- **Verified Checks (`S-P4-T01..S-P4-T07`):**
  - `python -m stackhand.sandbox.openapi_export` -> PASS
  - `frontend-sandbox`: `./node_modules/.bin/tsc --noEmit` -> PASS (0 errors)
  - `frontend-sandbox`: `npm run build` -> PASS (`dist/index.html`, CSS, JS in 379ms)
  - `frontend-sandbox`: `npm test -- --run` -> PASS (**8 test files, 23 tests passed**)
  - `.venv/bin/ruff check stackhand/sandbox pytests/sandbox` -> PASS (`All checks passed!`)
  - `.venv/bin/mypy --follow-imports=silent stackhand/sandbox` -> PASS (`Success: no issues found in 15 source files`)
  - `.venv/bin/pytest -q pytests/sandbox` -> PASS (**78 passed**, 0 failed, 0 skipped)
  - Full backend regression (`pytests/{sandbox,app,handles,eval,agents,inference}`) -> **1072 passed, 4 skipped** (3 worktree-only failures for unbuilt read-only product `frontend/dist` & `frontend/node_modules`)
- **Phase Coder Hygiene:** `Phase S-P4 Coder` retired/killed after verification.

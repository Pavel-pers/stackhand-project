# Group S — Progress Log

## Status
- **Initialized:** 2026-12-10
- **Group Plan:** `docs/plans/S/README.md` (`S-P1`..`S-P4` + Wave 2 Audit Alignment `S-P5`)
- **Active Phase:** `S-P5` completed & verified (awaiting Root merge to `main`)
- **Last Synced `main`:** `b2d3583` (includes `S-P1`..`S-P4`, `H-P12`, `E-F10`)

## Phase History

### `S-P1` — Contract, 36-Handle Matrix, Stand Presets & API Skeleton (`S01`–`S03`)
- **Status:** Completed & merged to `main` (`f8707ca` / `da768d0`).

### `S-P2` — Batched SSH Mutators, 17 Type-A History Builder & Stackhand Sync (`S04`–`S06`)
- **Status:** Completed, merged to `main` (`345826d`), and **Root `CP-S1` PASSED 40/40 live across all 5 stand VPSes** (`6994921`, `wg-stand` 5/5 intact, `restore_stand_i` 6.0s).

### `S-P3` — Standalone Sandbox Web SPA (`frontend-sandbox/`, `S07`–`S09`)
- **Status:** Completed, merged to `main` (`4330be9` / `4875656`), and **Root `CP-S2` Chromium Audit completed** (`da1dd2d`).

### `S-P4` — `CP-S2` UX Fixes, 1-Click Incident & Demo Presets, Stand I Restore Dialog & `SANDBOX.md` (`S10`–`S12`)
- **Status:** Completed & merged to `main` (`74b6326` / `ca51659`).

### `S-P5` — Wave 2 Alignment: Unified Group H (`H-P12`) + Group E (`E-F10`) Canonical Telegraf v1 Schema
- **Status:** Completed & verified, submitted to Root for merge.
- **Branches & Commits:**
  - `group-S-code`: `958d0a9` (`stackhand/sandbox/history_builder.py` & `pytests/sandbox/test_history_builder.py` only; 0 API/OpenAPI drift, 0 private sibling accesses, 0 secrets/personal paths)
  - `group-S-docs`: updated in this phase commit
- **Implemented:**
  - Single source of truth for `tags.kind` in `stackhand/sandbox/history_builder.py`: `_canonical_kind(src)` derived directly from `stackhand.handles.profiles.SOURCES_BY_NAME[src].kind` (`9 metric`, `2 snapshot` [`jobs`, `backup_files`], `6 event`), cross-referenced with `METRIC_SOURCES` / `SNAPSHOT_SOURCES` / `EVENT_SOURCES` from `stackhand.eval.history_gen`.
  - Canonical `jobs` (`kind="snapshot"`) batch emitter (`jobs_count`, `jobs_json`, `snapshot_complete=True`) supporting populated and empty job snapshots.
  - Canonical `backup_files` (`kind="snapshot"`) per-directory snapshot emitter (`tags.path == tags.target`, `status="ok"`, `file_count`, `files_json`, `total_bytes`, optional `latest_mtime`) supporting single, empty, and multi-directory snapshots + synchronized `ToolkitManifest` entries.
  - Canonical `dirs` (`name="dirs"`, BOTH `tags.path` & `tags.dir`, `inaccessible_count`, `inaccessible_paths`), `container_resources` (Telegraf 1.40 `docker` engine summary + per-container `docker_container_{cpu,mem,blkio,net}`), `process` (canonical `inputs.procstat` with unix-ns `created_at` & zero raw `/proc` `read_bytes`/`write_bytes`), `web_probe` (canonical `http_response` omitting `response_time`/`http_response_code` on failed connections), and aligned event measurement names & `event_ts` across all 6 event sources (`job_run`, `service_event`, `auth`, `log_error`, `web_error`, `container_event`).
  - Strengthened `pytests/sandbox/test_history_builder.py` with explicit 17-source cross-layer parity test (`validate_observation_line` [E] + `parse_observation_line` & `verify_manifest_readiness` [H] + all 14 real `HandleExecutor` Type-A handles) plus empty `jobs`, empty/multi-dir `backup_files`, and failed `web_probe` edge-case tests.
- **Verified Checks:**
  - `.venv/bin/pytest pytests/sandbox --tb=short` -> PASS (**80 passed**, 0 failed, 0 skipped; up from 16 pre-alignment failures)
  - `.venv/bin/ruff check stackhand/sandbox pytests/sandbox` -> PASS (`All checks passed!`)
  - `.venv/bin/mypy --follow-imports=silent stackhand/sandbox` -> PASS (`Success: no issues found in 15 source files`)
  - `.venv/bin/mypy --follow-imports=silent pytests/sandbox/test_history_builder.py` -> PASS (`Success: no issues found in 1 source file`)
  - `git diff frontend-sandbox/src/api/` -> empty (0 OpenAPI drift); `test_cli_openapi.py` & `test_presets_and_hygiene.py` PASS
  - Full repository `.venv/bin/pytest pytests/ -q` -> **1108 passed, 5 skipped** (4 worktree-only failures solely for unbuilt read-only product `frontend/dist` & `frontend/node_modules`; 0 failures across sandbox, handles, eval, agents, inference, and backend app)
- **Phase Coder Hygiene:** `Phase S-P5 Coder` retired/killed after verification.

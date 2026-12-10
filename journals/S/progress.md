# Group S — Progress Log

## Status
- **Initialized:** 2026-12-10
- **Group Plan:** `docs/plans/S/README.md` (`S-P1`..`S-P4`, validated by 3 independent review passes)
- **Active Phase:** `S-P2` completed (awaiting Root merge to `main`, live `CP-S1` checkpoint across 5 VPSes, and go-ahead for `S-P3`)
- **Last Synced `main`:** `3c51ceb` (includes `S-P1`, `A-11`, `H-P10`, `U-P10`)

## Phase History

### `S-P1` — Contract, 36-Handle Matrix, Stand Presets & API Skeleton (`S01`–`S03`)
- **Status:** Completed & merged to `main` (`f8707ca` / `da768d0`).
- **Highlights:** `stackhand/sandbox/{models,matrix,presets,status,jobs,api,openapi_export,__main__}.py`, 36-handle catalog-synced matrix, 4-stand presets (`M`/`I`/`K`/`K-20`), 45 passing tests, OpenAPI & strict-TS contract.

### `S-P2` — Batched SSH Mutators, 17 Type-A History Builder & Stackhand Sync (`S04`–`S06`)
- **Status:** Completed & verified, submitted to Root for merge & live `CP-S1`.
- **Branches & Commits:**
  - `group-S-code`: `b4aa824` (19 files: 11 new, 8 updated; strictly within `stackhand/sandbox/`, `pytests/sandbox/`, `frontend-sandbox/src/api/`)
  - `group-S-docs`: updated in this phase commit
- **Implemented:**
  - `stackhand/sandbox/cert_builder.py`: real self-signed X.509 cert + key PEM via `cryptography.x509` with `+12h` buffer (`math.floor(...) // 86400 == remaining_days` verified against real `oneshot.web_cert_expiry` for `-365, -5, 0, 5, 30, 364, 365`), CN + SAN, `not_before < not_after`, no key in `repr`.
  - `stackhand/sandbox/history_builder.py`: generates all **17** Type-A sources + canonical `/etc/stackhand/manifest.json` (`ToolkitManifest`) anchored to `apply_started_at` (UTC + `Europe/Moscow` for `02:00` backups & `:15` cron), omits `tags.installation_id`, passes BOTH `validate_observation_line` AND `parse_observation_stream` (non-empty `fields.position`), 14d constant-capacity `volumes` growth (`forecast_days`), 7d `cpu`/`mem`/`diskio`/`jobs`/`job_runs`, retention caps (`7`/`31`), all **6** `LoggerMode`s (`frozen_synthetic`, `live_telegraf`, `stale`, `empty`, `permission_denied`, `absent`), and `sync_backup_path_with_passport` verified with real `extract_backup_dirs_from_passport`.
  - `stackhand/sandbox/remote_mutator.py`: hard `assert_allowed_live_target` (`assert_not_clean_probe` + `bastion-svc` & unlisted-host rejection BEFORE SSH), single batched reversible remote Python script via `asyncssh` (`eval-seed`, `sudo -n -u root -- python3 -`), reversible cleanup first, `stackhand-sandbox-load.service` (`PR_SET_NAME <= 15B`, RAM `<= 65% MemAvailable`), direct ISO-8601 `host.log_excerpt` + `chmod 000`, `10-stackhand-sandbox.conf` (`0644`, unconditional `AllowUsers` preserving `root`/`eval-seed`/`evalbot`, `sshd -t` before reload + rollback on failure), Nginx/Apache config & logs (`example-trade.{access,error}.log`, `1c-access.log`), per-host Docker containers (`acc-01` vs `cafe-05`) & `web-01` `/var/lib/docker` marker without `/var/run/docker.sock`, plus `restore_stand_i` with full `telegraf` purge.
  - `stackhand/sandbox/stackhand_sync.py`: Step-0 quiesce/abort (`protected_install=True` -> `409` & 0 SSH; active session `POST /sessions/{id}/input` `stop` handling `protected_phase` abort vs `session_closed` continue), Step-2 `POST /internal/sandbox/reset` with real in-memory `evalbot_ed25519` PEM (0 secret leaks), strict refusal on live `--env client` (`StackhandClientModeError`, NO silent SQLite fallback), and offline-only atomic 6-table SQLite fallback (`create_sqlite_engine` + `ServerRepository`).
  - `stackhand/sandbox/engine.py`, `api.py`, `jobs.py`, `models.py`, `__main__.py`, `openapi_export.py`: `LiveApplyBackend` wired as default (`--dry-run` selects `DryRunApplyBackend`), `POST /api/restore-stand-i` (Step-0 `409`, single-job `409`, SSE, updates `GET /api/state` to `applied_stand="I"`), regenerated `frontend-sandbox/src/api/{openapi.json,types.ts}`.
  - `stackhand/sandbox/smoke_cp_s1.py`: live `CP-S1` verification helper (`assert_smoke_targets_safe`, `check_wg_stand_intact`, `build_cp_s1_verification_plan`, `run_cp_s1_smoke`).
- **Verified Checks (`S-P2-T01..S-P2-T11`):**
  - `.venv/bin/ruff check stackhand/sandbox pytests/sandbox` -> PASS (`All checks passed!`)
  - `.venv/bin/mypy --follow-imports=silent stackhand/sandbox` -> PASS (`Success: no issues found in 15 source files`)
  - `tsc --noEmit --strict` on regenerated `frontend-sandbox/src/api/types.ts` -> PASS
  - `.venv/bin/pytest pytests/sandbox` -> PASS (`73 passed`, 45 S-P1 + 28 S-P2)
  - Full backend regression (`pytests/{sandbox,app,handles,eval,agents,inference}`) -> `1065 passed, 4 skipped` (3 worktree-only failures in `pytests/app/` requiring unbuilt git-ignored `frontend/dist` & `frontend/node_modules`)
- **Deferred Checks (tracked in `plan-notes.md`):**
  - Live 5-VPS `CP-S1` run (`stackhand.sandbox.smoke_cp_s1.run_cp_s1_smoke`) -> executed by Root immediately after `S-P2` merge.
  - React SPA (`frontend-sandbox/`) -> `S-P3` + Root `CP-S2`.
- **Phase Coder Hygiene:** `Phase S-P2 Coder` retired/killed after verification.

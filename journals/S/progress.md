# Group S — Progress Log

## Status
- **Initialized:** 2026-12-10
- **Group Plan:** `docs/plans/S/README.md` (`S-P1`..`S-P4`, validated by 3 independent review passes)
- **Active Phase:** `S-P1` completed (awaiting Root merge to `main` and go-ahead for `S-P2`)
- **Last Synced `main`:** `1cab6e5` (includes `A-11` and `H-P10`)

## Phase History

### `S-P1` — Contract, 36-Handle Matrix, Stand Presets & API Skeleton (`S01`–`S03`)
- **Status:** Completed & verified, submitted to Root for merge.
- **Branches & Commits:**
  - `group-S-code`: `cf71b79` (18 files: `stackhand/sandbox/` 9 modules, `pytests/sandbox/` 7 files, `frontend-sandbox/src/api/{openapi.json,types.ts}`)
  - `group-S-docs`: updated in this phase commit
- **Implemented:**
  - `stackhand/sandbox/models.py`: full declarative Pydantic v2 schema (`StandId`, `ConnectionMode`, `HostKind`, 6 `LoggerMode` values, U01 `ServerPassportConfig`, secret-free `OnboardingHint`, `ServerCapabilities`, `LiveStateConfig`, `HistoryStateConfig`, `SandboxDesiredState`, `ApplyJobState`, `AppliedStateSnapshot`, `SandboxStatusResponse`), `validate_desired_state` with `assert_not_clean_probe` + `ALLOWED_LIVE_VPS_HOSTS` (`403` on `clean-probe`/`bastion-svc`), U01 validation (`tags_short_desc` 1..30w; `full_desc`/`tags_full_desc` unbounded non-empty), canonical IP uniqueness, safe domain bounds (`ram_pct <= 65`, `cert_remaining_days >= -365`, `PR_SET_NAME <= 15B`).
  - `stackhand/sandbox/matrix.py`: `build_handles_matrix()` synced 1-to-1 with `HANDLES_BY_NAME` (`36` handles = `14 A` + `10 B` + `12 insp.*`; `host.now_inventory(hardware|os)` and `insp.hardware` marked `read_only_host_fact`).
  - `stackhand/sandbox/presets.py`: canonical defaults for `M`, `I` (`bad-ssh` `10.0.1.20`/`10.0.1.21` strictly in `stand_wg`), `K` (`cafe-05` + 5 DB-only), `K-20` (`cafe_count` `4/15/16/20`), per-host containers (`acc-01`, `cafe-05`), `web-01` Nginx logs, secret-free `eval-seed` onboarding hints.
  - `stackhand/sandbox/status.py`: async `StatusChecker` for 4 Stackhand states (`eval_ready`, `protected_install`, `client_mode`, `offline`), Ollama `/api/tags` + `/api/ps` + `BUILD_PROFILES`, boolean-only key presence.
  - `stackhand/sandbox/jobs.py`: `ApplyBackend` Protocol (`precheck` + `apply`), `DryRunApplyBackend`, `JobManager` (`409` concurrent apply lock, SSE event stream with replay, `AppliedStateSnapshot`).
  - `stackhand/sandbox/api.py`, `__main__.py`, `openapi_export.py`: independent FastAPI app (`127.0.0.1:8090`, optional `frontend-sandbox/dist` static mount), all 9 `/api/*` endpoints, CLI `python -m stackhand.sandbox`, deterministic OpenAPI JSON & strict-TS `frontend-sandbox/src/api/types.ts` export.
- **Verified Checks (`S-P1-T01..S-P1-T08`):**
  - `.venv/bin/ruff check stackhand/sandbox pytests/sandbox` -> PASS (`All checks passed!`)
  - `.venv/bin/mypy --follow-imports=silent stackhand/sandbox` -> PASS (`Success: no issues found in 9 source files`; plain `mypy stackhand/sandbox` has `0` errors in `stackhand/sandbox/` and 359 pre-existing transitive errors in `stackhand/eval/`)
  - `.venv/bin/pytest -q pytests/sandbox` -> PASS (`45 passed`)
  - `tsc --noEmit --strict` on `frontend-sandbox/src/api/types.ts` -> PASS
  - Full backend regression (`pytests`): `1008 passed, 4 skipped` (4 worktree-only failures in Group U/CP2 tests requiring unbuilt git-ignored `frontend/dist` and `frontend/node_modules`)
- **Deferred Checks (tracked in `plan-notes.md`):**
  - Live `LiveApplyBackend` (SSH mutators, 17 Type-A sources, live `POST /internal/sandbox/reset`, `POST /api/restore-stand-i`) -> `S-P2` + Root checkpoint `CP-S1`.
  - React SPA UI (`frontend-sandbox/`) -> `S-P3` + Root checkpoint `CP-S2`.
- **Phase Coder Hygiene:** `Phase S-P1 Coder` retired/killed after verification.

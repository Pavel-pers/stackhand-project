# Group H (Handles, Toolkits & Telegraf) — Progress Log

## Current Status
- **Completed Phases:**
  - `H-P1` (H01–H03, H06) — **MERGED** into `main@eb2e0c4`
  - `H-P2` (H04, H09, H10, type B part of H11–H12) — **READY FOR MERGE** (`group-H-code@143eb6e`)
- **Next Phase:** `H-P3` (H05: live clean-VM install probe on `clean-probe`, `164.92.107.75`, & §11 timeout proposal) — unblocked by `E-F01` handoff (`runs/e07-clean-probe/`) as soon as Root merges `H-P2`!
- **Latest `group-H-code` commit:** `143eb6ed099d3f5f56aaf204fe04d82ca4df7c6b` (`143eb6e`, merged `main@867f027`; `main@f53450b` only adds `frontend/package*.json`, zero overlap)
- **Worktrees:**
  - Senior (docs/journals only): `/Users/ppers/self-projects/stackhand-worktrees/senior-H` (`group-H-docs`)
  - Coder (application code): `/Users/ppers/self-projects/stackhand-worktrees/coder-H` (`group-H-code`)
- **Owned Code Paths:** `stackhand/handles/`, `pytests/handles/`

## Phase Tracker
| Phase | Scope (Tasks) | Status | Code Commit | Docs Commit | Key Checks |
|---|---|---|---|---|---|
| H-P1 | H01–H03, H06: 36-handle catalog, strict Pydantic schemas, Russian descriptions, semantic validation & exact 9-row dictionary, `Observation`/`HandleError` + excerpt-aware ~2k token truncation, inspector checklist | Merged (`eb2e0c4`) | `6815854` (`b14e2fe`) | `70c5717` (`f63bf72`) | H-P1-T01..T10 (40/40 handles, 85/85 repo, ruff + mypy green) |
| H-P2 | H04, H09, H10, part H11–H12: AsyncSSH transport, preflight, `before_delegate`, 12 `insp.*`, 10 type B handles, `HandleExecutor` | Ready for Merge | `143eb6e` | pending commit | H-P2-T01..T12 (78/78 handles, 269/269 repo, ruff + mypy green) |
| H-P3 | H05: Clean-VM install probe (`clean-probe`, `164.92.107.75`) & §11 timeout proposal | Next (E-F01 ready; awaits H-P2 merge) | — | — | H-P3-T01..T08 |
| H-P4 | H07: Telegraf profiles (17 `src`), manifests, JSONL observations & coverage proofs | Pending (depends on H-P3 + Root §11 timeout decision) | — | — | H-P4-T01..T09 |
| H-P5 | H08, finish H11–H12: 14 type A history handles + all 24 working handles | Pending (depends on H-P2, H-P4) | — | — | H-P5-T01..T15 |
| H-P6 | H13–H14: System install, rollback, receipts, uninstall & re-add boundary | Pending (depends on H-P3, H-P4, H-P5) | — | — | H-P6-T01..T12 |
| H-P7 | H15: End-to-end real-data acceptance with A, I, U, E | Pending (depends on H-P1..H-P6, E-F04, A, I, U) | — | — | H-P7-T01..T12 |

## Completed Phase History

### Phase H-P1 (2026-12-10, merged `eb2e0c4`)
- Implemented `catalog.py`, `results.py`, `validation.py`, `checklist.py`, `__init__.py` (all 36 handles, strict Pydantic schemas, pure Russian descriptions, 9-row semantic dictionary, excerpt-aware ~2k token truncation, 6-category inspector checklist).
- Verified `H-P1-T01..T10`: 40/40 handles tests, 85/85 repo tests, ruff & mypy clean. Directly integrated by `A-01`, `U-P1`, and `I-2` with zero adapters.

### Phase H-P2 (2026-12-10, ready for merge at `143eb6e`)
- **Implemented Modules (`stackhand/handles/`):**
  - `ssh.py`: `Connection` (`private_key: bytes | str`, redacted, mandatory `known_hosts`), `InstallPolicy`, `ProfileInstallPolicies`, `PathStat`, `DirEntry`, `CommandResult`, `TransportFailure`, `HostSession`, `HostReader` (2-attempt 5s connect retry, 0 retry on `HostKeyNotVerifiable`/`KeyImportError` or post-connect `infra`, `before_delegate`, profile-aware `preflight` with `-k -n -l` + `PASSWD:` guard, `recheck_install_rights`, read-only allowlisted `run_fixed` + SFTP methods).
  - `_context.py`: `WebTargetConfig`, `WebAccessLogConfig`, `HostRuntimeContext`.
  - `inspection.py`: All 12 `insp.*` read-only handles + reusable read-only collectors (`collect_hardware`, `collect_os_info`, `collect_packages`, `collect_scheduler_jobs`, `collect_web_configs`).
  - `oneshot.py`: All 10 type B handles (`host.now_resources`, `host.now_inventory`, `host.path_size`, `host.log_excerpt`, `host.ssh_access`, `web.now_probe`, `web.access_excerpt`, `web.cert_expiry` via `cryptography.x509` leaf cert parsing, `docker.now_containers`, `docker.log_excerpt`), unified half-open `[start_utc, end_utc)` Python log filtering.
  - `executor.py`: `HandleImpl`, `IMPLEMENTED_HANDLES` (22 handles), `HandleExecutor` (`execute`, `register` for H-P5 extension, `implemented_names`, `is_implemented`), per-handle timeout (default 30s, overridable), `Observation.bounded()`, `TransportFailure` → `HandleError(infra)`, unfiltered propagation of unexpected Python exceptions.
  - `__init__.py`: Re-exported full H-P1 + H-P2 public API.
- **Verification (`pytests/handles/`):**
  - `H-P2-T01` through `H-P2-T12` all verified against embedded in-process `asyncssh.SSHServer` + SFTP servers with zero write operations and zero external VM contact (`clean-probe` untouched).
  - `pytests/handles/`: **78 passed** (0 failed, 0 skipped).
  - Full repo `pytests/` (`agents`, `app`, `eval`, `handles`, `inference`): **269 passed in 35.46s** (0 failed, 0 skipped).
  - `ruff check stackhand/handles pytests/handles`: **All checks passed!**
  - `mypy stackhand/handles pytests/handles`: **Success: no issues found in 20 source files**.
- **Coder Hygiene:** Phase H-P2 coder (`9de6d1e5-48b2-4f62-9c38-09847cd5429e`) terminated after final verification.

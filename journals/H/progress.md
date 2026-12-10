# Group H (Handles, Toolkits & Telegraf) — Progress Log

## Current Status
- **Completed Phases:**
  - `H-P1` (H01–H03, H06) — **MERGED** into `main@eb2e0c4`
  - `H-P2` (H04, H09, H10, type B part of H11–H12) — **MERGED** into `main@84b2c21`
  - `H-P3` (H05: live clean-VM install/rollback probe on `clean-probe`, `164.92.107.75`, & §11 timeout proposal) — **READY FOR MERGE** (`group-H-code@e3bc893`)
- **Next Phase:** `H-P4` (H07: Telegraf profiles for all 17 `src`, manifests, live records & coverage proofs) — awaiting Root merge of `H-P3` + Root §11 install timeout decision (RD-003)!
- **Latest `group-H-code` commit:** `e3bc8932e90702ee5233d9b80811f8e77d90c2ff` (`e3bc893`, synced with `main@4c7c1b8`)
- **Worktrees:**
  - Senior (docs/journals only): `/Users/ppers/self-projects/stackhand-worktrees/senior-H` (`group-H-docs`)
  - Coder (application code): `/Users/ppers/self-projects/stackhand-worktrees/coder-H` (`group-H-code`)
- **Owned Code Paths:** `stackhand/handles/`, `pytests/handles/` (plus Root-authorized `runs/h05-clean-probe/` for H05 live evidence)

## Phase Tracker
| Phase | Scope (Tasks) | Status | Code Commit | Docs Commit | Key Checks |
|---|---|---|---|---|---|
| H-P1 | H01–H03, H06: 36-handle catalog, strict Pydantic schemas, Russian descriptions, semantic validation & exact 9-row dictionary, `Observation`/`HandleError` + excerpt-aware ~2k token truncation, inspector checklist | Merged (`eb2e0c4`) | `6815854` (`b14e2fe`) | `70c5717` (`f63bf72`) | H-P1-T01..T10 (40/40 handles, 85/85 repo, ruff + mypy green) |
| H-P2 | H04, H09, H10, part H11–H12: AsyncSSH transport, preflight, `before_delegate`, 12 `insp.*`, 10 type B handles, `HandleExecutor` | Merged (`84b2c21`) | `143eb6e` (`f467518`) | `b8c88ac` (`f10af22`) | H-P2-T01..T12 (78/78 handles, 269/269 repo, ruff + mypy green) |
| H-P3 | H05: Live clean-VM install probe (`clean-probe`, `164.92.107.75`) & §11 timeout proposal | Ready for Merge | `e3bc893` | pending commit | H-P3-T01..T08 (92/92 handles, 487/487 repo, 12/12 live cold repeats + T06/T07/T08, ruff + mypy green) |
| H-P4 | H07: Telegraf profiles (17 `src`), manifests, JSONL observations & coverage proofs | Next (awaits H-P3 merge & §11 decision) | — | — | H-P4-T01..T09 |
| H-P5 | H08, finish H11–H12: 14 type A history handles + all 24 working handles | Pending (depends on H-P2, H-P4) | — | — | H-P5-T01..T15 |
| H-P6 | H13–H14: System install, rollback, receipts, uninstall & re-add boundary | Pending (depends on H-P3, H-P4, H-P5) | — | — | H-P6-T01..T12 |
| H-P7 | H15: End-to-end real-data acceptance with A, I, U, E | Pending (depends on H-P1..H-P6, E-F04, A, I, U) | — | — | H-P7-T01..T12 |

## Completed Phase History

### Phase H-P1 (2026-12-10, merged `eb2e0c4`)
- Implemented `catalog.py`, `results.py`, `validation.py`, `checklist.py`, `__init__.py` (all 36 handles, strict Pydantic schemas, pure Russian descriptions, 9-row semantic dictionary, excerpt-aware ~2k token truncation, 6-category inspector checklist). Directly integrated by `A-01`, `A-02`, `U-P1`, `I-2`, and `E-F02`.

### Phase H-P2 (2026-12-10, merged `84b2c21`)
- Implemented `ssh.py`, `_context.py`, `inspection.py`, `oneshot.py`, `executor.py` (H04 AsyncSSH transport + `preflight`/`before_delegate`/`recheck_install_rights`, all 12 `insp.*`, all 10 type B handles incl. `host.ssh_access` and `web.cert_expiry`, `HandleExecutor`). Live-integrated by `U-P4` (`H04PreflightChecker`) and `A-04`.

### Phase H-P3 (2026-12-10, ready for merge at `e3bc893`)
- **Implemented Modules (`stackhand/handles/`):**
  - `probe.py`: 12 verbatim canonical `argv` from `stackhand-H05-probe-argv.json`, `H05_INSTALL_POLICIES`, 4 profile specs (`host`=11, `host-web`=15, `host-docker`=13, `host-web-docker`=17 mandatory inputs), `capture_file_boundaries`, `verify_first_records_from_files` (enforcing post-boundary writes, 2nd `cpu` sample, `n_containers=0`, `coverage/open`, distinct `site`/`target`/`input`), pipelined single-session SFTP polling, `run_h05_probe_step`, `evaluate_cleanup_audit` (integrating `stackhand.eval.probe_host`), `run_h05_trial`, `propose_install_timeout`, `build_h05_probe_report`.
  - `h05_probe_script.py`: self-contained stdlib Python 3.10+ generator for root-owned `/usr/local/libexec/stackhand-h05-probe` (`check`/`apply`/`rollback`, verified InfluxData GPG key `24C975CBA61A024EE1B631787C3D57159FC2F927`, official `telegraf` install, 5 stdlib `exec`/`execd` collectors, `eval-seed` fault marker `/run/stackhand-h05-fault-after-config`, reverse idempotent rollback preserving pre-existing resources).
- **Live Measurements on `clean-probe` (`164.92.107.75`, Ubuntu 22.04.5 LTS, `telegraf 1.40.4-1`, cold apt cache, `N=3` × 4 profiles = 12/12):**
  - `host` (11): `26.59 / 28.09 / 26.63 s` (max `28.09 s`, spread `1.50 s`, rollback `11.81–12.79 s`, `3/3` clean `0` diffs)
  - `host-web` (15): `27.95 / 26.00 / 26.89 s` (max `27.95 s`, spread `1.95 s`, rollback `16.72–16.94 s`, `3/3` clean `0` diffs)
  - `host-docker` (13): `28.88 / 27.39 / 26.59 s` (max `28.88 s`, spread `2.29 s`, rollback `11.78–13.15 s`, `3/3` clean `0` diffs)
  - `host-web-docker` (17): `26.84 / 26.41 / 26.44 s` (max `26.84 s`, spread `0.44 s`, rollback `16.79–17.53 s`, `3/3` clean `0` diffs)
  - Live `H-P3-T06` (`failure_step="start_logger"`, rollback `0` diffs, `server_records_added=0`), `H-P3-T07` (`cleanup-diff.json` `dirty` preserved after clean `restored.json`), `H-P3-T08` (foreign `vm_id`/`snapshot_id`/`host_address` → `valid=False`), final E07 restoration verified (`paths`/`packages`/`unit_files`/`users`/`groups` all `0` diffs, original 1714-byte stub restored, `verify_probe_access` `12/12 + 12/12 + 3/3` PASS).
  - **§11 Timeout Recommendation:** **`90 s` (or `120 s` conservative)** — automatic formula gives `60 s` (2× max `28.88 s`), while first cold-CDN apt run hit `30.21 s` on `install_packages` alone (×2.3 network variability).
- **Evidence Artifacts:** `runs/h05-clean-probe/` (101 files, `assert_no_secrets` = 0 secrets, `report.json` + `report.md`).
- **Verification:** `pytests/handles/`: **92 passed**; full repo `pytests/` (after `npm --prefix frontend run build`): **487 passed, 0 failed, 0 skipped**; `ruff` clean; `mypy` clean across 23 source files.
- **Coder Hygiene:** Phase H-P3 coder (`53059b3b-ee48-40c2-9995-a546ae1ab4e6`) terminated after final verification.

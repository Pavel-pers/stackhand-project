# Group H (Handles, Toolkits & Telegraf) — Progress Log

## Current Status
- **Completed Phases:**
  - `H-P1` (H01–H03, H06) — **MERGED** into `main@eb2e0c4`
  - `H-P2` (H04, H09, H10, type B part of H11–H12) — **MERGED** into `main@84b2c21`
  - `H-P3` (H05: live clean-VM install/rollback probe on `clean-probe` & §11 timeout proposal) — **MERGED** into `main@6ac1ce4`; Root locked **`RD-005` (`120 s` install / `60 s` rollback & uninstall)**
  - `H-P4` (H07: 17-`src` Telegraf profiles, manifests, 6 stdlib collectors, observations/coverage/volume + Ollama `v0.40.21` `$ref` inlining fix) — **MERGED** into `main@a385461` (**live L40 confirmed 9/9 tool calls accepted, 0-char render diff, -764 tokens/turn** in `main@6cc32b9`!)
  - `H-P5` (H08, finish H11–H12: all 14 Type-A history handles + all 36 catalog handles executable through `HandleExecutor` + Group I `load_text_token_counter` verification) — **READY FOR MERGE** (`group-H-code@6e3111f`)
- **Next Phase:** `H-P6` (H13–H14: system toolkit install, rollback, receipts, compensation, uninstall & re-add boundary on live `clean-probe`) — ready to launch immediately after Root merges `H-P5`!
- **Latest `group-H-code` commit:** `6e3111f77120de7d7927c731d70ac7a6657e5c5c` (`6e3111f`, merged `main@4d5ef7c`; zero overlap with `main@44a802a` I-5 re-check reports)
- **Worktrees:**
  - Senior (docs/journals only): `/Users/ppers/self-projects/stackhand-worktrees/senior-H` (`group-H-docs`)
  - Coder (application code): `/Users/ppers/self-projects/stackhand-worktrees/coder-H` (`group-H-code`)
- **Owned Code Paths:** `stackhand/handles/`, `pytests/handles/`

## Phase Tracker
| Phase | Scope (Tasks) | Status | Code Commit | Docs Commit | Key Checks |
|---|---|---|---|---|---|
| H-P1 | H01–H03, H06: 36-handle catalog, strict Pydantic schemas, Russian descriptions, semantic validation & exact 9-row dictionary, `Observation`/`HandleError` + excerpt-aware ~2k token truncation, inspector checklist | Merged (`eb2e0c4`) | `6815854` (`b14e2fe`) | `70c5717` (`f63bf72`) | H-P1-T01..T10 (40/40 handles, 85/85 repo, ruff + mypy green) |
| H-P2 | H04, H09, H10, part H11–H12: AsyncSSH transport, preflight, `before_delegate`, 12 `insp.*`, 10 type B handles, `HandleExecutor` | Merged (`84b2c21`) | `143eb6e` (`f467518`) | `b8c88ac` (`f10af22`) | H-P2-T01..T12 (78/78 handles, 269/269 repo, ruff + mypy green) |
| H-P3 | H05: Live clean-VM install probe (`clean-probe`, `164.92.107.75`) & §11 timeout proposal | Merged (`6ac1ce4`) | `e3bc893` (`77bf38b`) | `9a2f06a` (`f082643`) | H-P3-T01..T08 (92/92 handles, 487/487 repo, 12/12 live cold repeats, RD-005 120s/60s locked) |
| H-P4 | H07: Telegraf profiles (17 `src`), manifests, collectors, observations/coverage/volume, live verification + Ollama `$ref` fix | Merged (`a385461`) | `ddd71f7` | `26e0b2b` | H-P4-T01..T09 + Ollama `$ref` (119/119 handles, live L40 I10 100% PASS) |
| H-P5 | H08, finish H11–H12: 14 type A history handles + all 36 catalog handles executable + Group I token counter | Ready for Merge | `6e3111f` | pending commit | H-P5-T01..T15 + Group I `load_text_token_counter` + `history_gen` compat (141/141 handles, 732/732 repo, ruff + mypy green) |
| H-P6 | H13–H14: System install, rollback, receipts, uninstall & re-add boundary | Next (awaits H-P5 merge) | — | — | H-P6-T01..T12 |
| H-P7 | H15: End-to-end real-data acceptance with A, I, U, E | Pending (depends on H-P6, A-07, U-P7, E) | — | — | H-P7-T01..T12 |

## Completed Phase History

### Phase H-P1–H-P4 (Merged `eb2e0c4`, `84b2c21`, `6ac1ce4`, `a385461`)
- H-P1: 36-handle catalog, strict schemas, 9-row dictionary, `Observation`/`HandleError`, inspector checklist.
- H-P2: AsyncSSH transport, preflight, `before_delegate`, 12 `insp.*`, 10 type B handles, `HandleExecutor`.
- H-P3: Live H05 probe on `clean-probe` (`12/12` cold installs `26.00–28.88 s`, `12/12` `0`-diff rollbacks, `RD-005` `120 s` / `60 s`).
- H-P4: 17-`src` Telegraf profiles, 6 stdlib collectors, observations/coverage/volume engine, live 4 MiB rotation & `16/17` `src` verification on `clean-probe`, plus Ollama `v0.40.21` `$ref` inlining fix (live L40 confirmed 9/9 tool calls accepted, -764 tokens/turn).

### Phase H-P5 (2026-12-10, ready for merge at `6e3111f`)
- **Implemented Modules (`stackhand/handles/`):**
  - `_context.py`: Extended `HostRuntimeContext` (100% backwards compatible) with `log_dir`, `installation_id`, `install_started_at`, `installation_file_boundaries`, `observed_units`, `source_expected_steps`, and helper methods `now_utc()`, `install_started_at_ts()`, `expected_step_for(src)`.
  - `history.py`: Unified SFTP rotated-file loader `load_source_observations` (dual archive naming `<src>.<YYYY-MM-DD>-<unix>.jsonl` & `<src>.jsonl.<n>`, `7`/`31` archive cap, installation boundary isolation, position deduplication vs uncertain cross-file repeat warnings, corrupt/unsupported-version degradation warnings, earliest-available tracking) + ALL **14 Type-A history handles** (`host.load_peaks`, `host.load_profile`, `host.volumes_usage`, `host.dir_sizes`, `host.process_top`, `host.service_events`, `host.auth_events`, `host.sched_jobs`, `host.backup_files`, `host.log_errors`, `web.errors`, `web.probes`, `docker.container_events`, `docker.container_resources`) with dual-format support for both live `h07_live_samples.json` and Group E `stackhand.eval.history_gen`.
  - `executor.py` & `__init__.py`: Registered all 14 Type-A handles into `IMPLEMENTED_HANDLES` (**36/36 catalog handles executable**), forwarded `observed_units` into `ValidationContext`, exported full public API.
- **Cross-Group Coordination:** Caught `local_agent.py` `type_a_handler` precedence ahead of coding; coordinated 2-line precedence guard with Senior A (merged in `A-06` `c60678f`) so all 236 `pytests/agents` + 101 `pytests/app` tests passed 100% green alongside all 36 live handles!
- **Verification:** `pytests/handles/`: **141 passed**; full repo `pytests/`: **732 passed, 0 failed, 0 skipped**; `ruff` clean; `mypy` clean across 31 source files; verified real Group I `load_text_token_counter` (`qwen38-27b` & `qwen36-35b-a3b`) on `Observation.bounded(..., limit=2000)`.
- **Coder Hygiene:** Phase H-P5 coder (`ab06c03c-753c-4ebe-912a-3ccfeb47f5bb`) terminated after verification.

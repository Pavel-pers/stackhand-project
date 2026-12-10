# Group H (Handles, Toolkits & Telegraf) — Progress Log

## Current Status
- **Completed Phases:**
  - `H-P1` (H01–H03, H06) — **MERGED** into `main@eb2e0c4`
  - `H-P2` (H04, H09, H10, type B part of H11–H12) — **MERGED** into `main@84b2c21`
  - `H-P3` (H05: live clean-VM install/rollback probe on `clean-probe` & §11 timeout proposal) — **MERGED** into `main@6ac1ce4`; Root locked **`RD-005` (`120 s` install / `60 s` rollback & uninstall)**
  - `H-P4` (H07: production Telegraf profiles for all 17 `src`, versioned manifests, 6 stdlib collectors, JSONL parser/coverage/volume engine, live verification on `clean-probe` + Ollama `v0.40.21` `$ref` inlining fix) — **READY FOR MERGE** (`group-H-code@ddd71f7`)
- **Next Phase:** `H-P5` (H08, finish H11–H12: all 14 type A history handles + integration of all 24 working handles + Group I `load_text_token_counter` verification) — ready to launch immediately after Root merges `H-P4`!
- **Latest `group-H-code` commit:** `ddd71f7017c86fdc8801186450bf6a60802316f8` (`ddd71f7`, synced with `main@11fd6ea`; zero file overlap with `main@4ccee71` U-P6)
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
| H-P4 | H07: Telegraf profiles (17 `src`), manifests, collectors, observations/coverage/volume, live verification + Ollama `$ref` fix | Ready for Merge | `ddd71f7` | pending commit | H-P4-T01..T09 + Ollama `$ref` (119/119 handles, 643/644 repo — 1 pre-inline `$defs` test in `pytests/agents/` flagged to A/Root, ruff + mypy green) |
| H-P5 | H08, finish H11–H12: 14 type A history handles + all 24 working handles | Next (awaits H-P4 merge) | — | — | H-P5-T01..T15 |
| H-P6 | H13–H14: System install, rollback, receipts, uninstall & re-add boundary | Pending (depends on H-P5) | — | — | H-P6-T01..T12 |
| H-P7 | H15: End-to-end real-data acceptance with A, I, U, E | Pending (depends on H-P5, H-P6, A, I, U, E) | — | — | H-P7-T01..T12 |

## Completed Phase History

### Phase H-P1 (2026-12-10, merged `eb2e0c4`)
- 36-handle catalog, strict Pydantic schemas, Russian descriptions, 9-row semantic validation dictionary, excerpt-aware ~2k token truncation, 6-category inspector checklist.

### Phase H-P2 (2026-12-10, merged `84b2c21`)
- AsyncSSH transport + `preflight`/`before_delegate`/`recheck_install_rights`, all 12 `insp.*`, all 10 type B handles, `HandleExecutor`.

### Phase H-P3 (2026-12-10, merged `6ac1ce4`)
- Live H05 probe (`12/12` cold-cache `telegraf 1.40.4-1` installs `26.00–28.88 s`, `12/12` `0`-diff rollbacks, live `T06`/`T07`/`T08`), resulting in Root `RD-005` (`120 s` install / `60 s` rollback & uninstall).

### Phase H-P4 (2026-12-10, ready for merge at `ddd71f7`)
- **Cross-Group Fix (`catalog.py`):** Recursively inlined `#/$defs/...` `$ref` nodes (incl. `host.log_errors.window.anyOf[0]`) and removed `$defs` right inside `Arguments.model_json_schema()` so Ollama `v0.40.21` parses all 17+ windowed handles natively as JSON objects while keeping `model_json_schema() == tool_schema()["function"]["parameters"]` and `anyOf` intact.
- **Implemented Modules (`stackhand/handles/`):**
  - `profiles.py`: All 17 canonical `src` (`13 host + 2 web + 2 docker`), `TOOLKIT_VERSION="1"`, `PINNED_TELEGRAF_VERSION="1.40.4-1"`, `RD-005` timeouts (`120.0`/`60.0`/`60.0`), `build_toolkit_manifest`, `render_telegraf_config` (Telegraf 1.40 `commands = [["/path"]]`, 0 `DeprecationWarning`, `24h` / `4MB`, `7` vs `31` archives), `is_archive_filename_for_src` (`<src>.<YYYY-MM-DD>-<unix>.jsonl`).
  - `collectors.py`: 6 pure-stdlib Python `exec`/`execd` collectors (`dirs`, `jobs`, `backup_files`, `journal`, `web_errors`, `docker_events`) with `coverage/open`/`advance`/`gap`, unbuffered `os.read` + `select.select`, direct `AF_UNIX` Docker socket streaming, readable-empty vs `chmod 000` backup dir distinction, and cursor/inode loss `gap` proofs.
  - `observations.py`: `parse_observation_line`/`stream`, `evaluate_event_coverage`, `evaluate_periodic_coverage`, `verify_manifest_readiness`, `project_monthly_volume`.
  - `probe.py`: Updated archive matching via `is_archive_filename_for_src`.
- **Live Verification on `clean-probe` (`164.92.107.75`):** Detailed in `journals/H/h07-profiles-report.md` and `pytests/handles/fixtures/h07_live_samples.json`: 4/4 profile TOML configs validated live by `telegraf 1.40.4-1` (`0` warnings/errors), `19/19` mandatory entries across `16/17` applicable `src` confirmed `ready=True` (plus `gpu` in `excluded`), live `logger -p user.err`, HTTP `502`, Docker `create`/`destroy`, empty-file `open@0`, rotation `gap` at 0 HTTP errors, live `4MB` Telegraf rotation (`rot_test.2026-12-10-1796876736.jsonl`), monthly volume & retention footprint measured, and `clean-probe` restored (`pre_h07` diff `0`, `toolkit_absent=True`, `verify_probe_access` `12/12 + 12/12 + 3/3` PASS).
- **Verification:** `pytests/handles/`: **119 passed**; `ruff` clean; `mypy` clean across 29 source files; full repo `pytest`: **643 passed, 1 failed** (only `pytests/agents/test_add_landmark_and_edges_a10_a11.py:1038,1050` popping pre-inline `$defs`, flagged to Senior A & Root).
- **Coder Hygiene:** Phase H-P4 coder (`906f4f8a-3d83-45c8-bd8a-79ccbebffbb3`) terminated after verification.

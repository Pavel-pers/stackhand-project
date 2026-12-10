# Group H (Handles, Toolkits & Telegraf) — Progress Log

## Current Status
- **Completed Phases:**
  - `H-P1` (H01–H03, H06) — **MERGED** into `main@eb2e0c4`
  - `H-P2` (H04, H09, H10, type B part of H11–H12) — **MERGED** into `main@84b2c21`
  - `H-P3` (H05: live clean-VM install/rollback probe on `clean-probe` & §11 timeout proposal) — **MERGED** into `main@6ac1ce4`; Root locked **`RD-005` (`120 s` install / `60 s` rollback & uninstall)**
  - `H-P4` (H07: 17-`src` Telegraf profiles, manifests, 6 stdlib collectors, observations/coverage/volume + Ollama `v0.40.21` `$ref` inlining fix) — **MERGED** into `main@a385461` (live L40 confirmed 9/9 tool calls accepted, -764 tokens/turn)
  - `H-P5` (H08, finish H11–H12: all 14 Type-A history handles + all 36/36 catalog handles executable + Group I `load_text_token_counter`) — **MERGED** into `main@28abfdf`
  - `H-P6` (H13–H14: production `SystemToolkitInstaller`, `reconcile_install`, `compensate_install`, `SystemServerRemover`, `installer_script.py`, re-add boundary + live verification on `clean-probe`) — **READY FOR MERGE** (`group-H-code@d314df9`)
- **Next & Final Phase:** `H-P7` (`H15`: end-to-end live-data stand acceptance across all 36 handles, H12 production promotion & joint A/I/U/E checks) — ready immediately after Root merges `H-P6` & unlocks the final acceptance wave!
- **Latest `group-H-code` commit:** `d314df9d8564a6fd3e1144913fe92e91240a3898` (`d314df9`, synced with `main@28abfdf`)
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
| H-P5 | H08, finish H11–H12: 14 type A history handles + all 36 catalog handles executable + Group I token counter | Merged (`28abfdf`) | `6e3111f` | `27df0be` | H-P5-T01..T15 + Group I `load_text_token_counter` + `history_gen` compat (141/141 handles, 732/732 repo, ruff + mypy green) |
| H-P6 | H13–H14: System install, rollback, receipts, reconcile/compensate, uninstall & re-add boundary | Ready for Merge | `d314df9` | pending commit | H-P6-T01..T12 + live `clean-probe` install/fault-rollback/reconcile/re-add/uninstall `0`-diff (157/157 handles, 765/765 repo, ruff + mypy green) |
| H-P7 | H15: End-to-end real-data acceptance with A, I, U, E | Next (awaits H-P6 merge) | — | — | H-P7-T01..T12 |

## Completed Phase History

### Phases H-P1–H-P5 (Merged `eb2e0c4`, `84b2c21`, `6ac1ce4`, `a385461`, `28abfdf`)
- All 36 catalog handles (`14 A + 10 B + 12 insp.*`) fully implemented & executable through `HandleExecutor`; live H05 probe (`RD-005` `120 s`/`60 s`); live 17-`src` Telegraf `1.40.4-1` profiles & 4 MiB rotation; live L40 Ollama `v0.40.21` `$ref` inlining verified 9/9 PASS; real Group I GGUF token counters & `history_gen.py` dual-format reading verified.

### Phase H-P6 (2026-12-10, ready for merge at `d314df9`)
- **Implemented Modules (`stackhand/handles/`):**
  - `installer_script.py`: Pure stdlib Python 3.10+ host lifecycle engine (JSON-over-stdin, 6 commands `install`/`finalize_ready`/`inspect_instance`/`rollback`/`compensate`/`uninstall`), `PROTECTED_PATHS` guard, `/var/lib/stackhand/instance.json` strict ownership/concurrency lock (`conflict` / `ownership_mismatch`), post-stop pre-install boundary capture on re-add, GPG-verified `telegraf=1.40.4-1`, reverse idempotent rollback preserving pre-existing packages/users/logs, and versioned uninstall.
  - `lifecycle.py`: `SystemToolkitInstaller` (directly conforms to `ToolkitInstaller` & `ReconcilableToolkitInstaller` with zero adapters, RD-005 `120 s`/`60 s`, pre-mutation `recheck_install_rights`, single-execution lock, pipelined SFTP `verify_manifest_readiness`, `reconcile_install`, `compensate_install`), `SystemServerRemover` (directly conforms to `ServerRemover` & `ServerDeletionService`, RD-005 `60 s`, `cleaned`/`partial`/`host_unreachable`/`failed`, `ownership_mismatch` guard), `ToolkitInstanceMetadata` (`to_host_runtime_context()`), `manifest_to_install_spec`, `ToolkitCatalogRegistry` / `MANIFEST_VERSIONS`.
  - `probe.py`: Fixed SFTP-only rotated-file boundary matching in `extract_new_bytes_beyond_boundary` when `pre.content_sha256` proves a new file started at byte 0 (HD-012).
  - `__init__.py`: Full public re-exports with zero import cycles.
- **Live Verification on `clean-probe` (`164.92.107.75`):**
  - Live `H-P6-T04`: fault marker `/run/stackhand-toolkit-fault-after-config` (`47.80 s`) → `failed_clean`, `failure_step="start_logger"`, `residual=()`, `compare_inventories` BEFORE restore = **`0` changes**.
  - Live `H-P6-T02`/`T03`/`T07`: install `live-op-1`/`live-srv-1` (`38.69 s` < `120 s`) → `outcome="ready"`, `11/11` `new_write=True` records passing U-P5 `validate_install_receipt`; fresh-instance `reconcile_install` → `ready` (`0` reinstalls).
  - Live `H-P6-T11`: re-add `live-op-2`/`live-srv-2` (`28.70 s`) over seeded 99% CPU archive + `OLD_SRV1_LIVE_SENTINEL` → `pre_offset=2015`; real `H-P5` `HandleExecutor` over SFTP (`evalbot`) returned `cpu_avgs=[1.893]` and excluded `old-srv1-live.service`; delayed `remove("live-srv-1")` & `compensate_install("live-op-1", "live-srv-1")` returned `ownership_mismatch` with `live-srv-2` untouched!
  - Live `H-P6-T09` + Clean Baseline: `remove("live-srv-2")` (`12.61 s` < `60 s`) → `cleaned`, `compare_inventories(pre_h_p6, post_h_p6)` WITHOUT restore script = **`0` changes across all 6 categories**, `toolkit_absent=True`, `verify_probe_access` = **`12/12 + 12/12 + 3/3` PASS**, 1714-byte E07 stub untouched!
- **Verification:** `pytests/handles/`: **157 passed**; full repo `pytests/`: **765 passed, 0 failed, 0 skipped**; `ruff` clean; `mypy` clean across 34 source files; zero secrets.
- **Coder Hygiene:** Phase H-P6 coder (`03b9a5d8-ff9e-4582-8e72-0926270e46be`) terminated after verification.

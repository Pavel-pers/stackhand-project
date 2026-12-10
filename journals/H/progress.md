# Group H (Handles, Toolkits & Telegraf) — Progress Log

## Current Status
- **ALL 7 PHASES COMPLETE (`H-P1`–`H-P7` / `H01`–`H15`)!**
  - `H-P1` (H01–H03, H06) — **MERGED** into `main@eb2e0c4`
  - `H-P2` (H04, H09, H10, type B part of H11–H12) — **MERGED** into `main@84b2c21`
  - `H-P3` (H05: live clean-VM install/rollback probe on `clean-probe` & §11 timeout proposal) — **MERGED** into `main@6ac1ce4`; Root locked **`RD-005` (`120 s` install / `60 s` rollback & uninstall)**
  - `H-P4` (H07: 17-`src` Telegraf profiles, manifests, 6 stdlib collectors, observations/coverage/volume + Ollama `v0.40.21` `$ref` inlining fix) — **MERGED** into `main@a385461` (live L40 confirmed 9/9 tool calls accepted, -764 tokens/turn)
  - `H-P5` (H08, finish H11–H12: all 14 Type-A history handles + all 36/36 catalog handles executable + Group I `load_text_token_counter`) — **MERGED** into `main@28abfdf`
  - `H-P6` (H13–H14: production `SystemToolkitInstaller`, `reconcile_install`, `compensate_install`, `SystemServerRemover`, `installer_script.py`, re-add boundary + live verification on `clean-probe`) — **MERGED** into `main@0a71740`
  - `H-P7` (H15: end-to-end live-data acceptance across all 36 handles, H12 production promotion, joint A/I/U/E checks, critical Linux `procfs`/`sysfs` `st_size == 0` chunked-SFTP fix + WAN inspection parallelization) — **COMPLETE, ready for Root merge** (`group-H-code@d82ebb76`, merged with `main@307068b`)
- **Worktrees:**
  - Senior (docs/journals only): `/Users/ppers/self-projects/stackhand-worktrees/senior-H` (`group-H-docs`)
  - Coder (application code): `/Users/ppers/self-projects/stackhand-worktrees/coder-H` (`group-H-code`)
- **Owned Code Paths:** `stackhand/handles/`, `pytests/handles/`
- **`clean-probe` Exclusive Lock Status:** **RELEASED** in spotless 0-diff E07 baseline (`compare_inventories` = `0` changes across all 6 categories, `toolkit_absent=True`, `verify_probe_access` = `12/12 + 12/12 + 3/3` PASS, 1714-byte E07 stub untouched, `/etc/ssh/sshd_config.d/50-cloud-init.conf` restored to `0600`).

## Phase Tracker
| Phase | Scope (Tasks) | Status | Code Commit | Docs Commit | Key Checks |
|---|---|---|---|---|---|
| H-P1 | H01–H03, H06: 36-handle catalog, strict Pydantic schemas, Russian descriptions, semantic validation & exact 9-row dictionary, `Observation`/`HandleError` + excerpt-aware ~2k token truncation, inspector checklist | Merged (`eb2e0c4`) | `6815854` (`b14e2fe`) | `70c5717` (`f63bf72`) | H-P1-T01..T10 (40/40 handles, 85/85 repo, ruff + mypy green) |
| H-P2 | H04, H09, H10, part H11–H12: AsyncSSH transport, preflight, `before_delegate`, 12 `insp.*`, 10 type B handles, `HandleExecutor` | Merged (`84b2c21`) | `143eb6e` (`f467518`) | `b8c88ac` (`f10af22`) | H-P2-T01..T12 (78/78 handles, 269/269 repo, ruff + mypy green) |
| H-P3 | H05: Live clean-VM install probe (`clean-probe`) & §11 timeout proposal | Merged (`6ac1ce4`) | `e3bc893` (`77bf38b`) | `9a2f06a` (`f082643`) | H-P3-T01..T08 (92/92 handles, 487/487 repo, 12/12 live cold repeats, RD-005 120s/60s locked) |
| H-P4 | H07: Telegraf profiles (17 `src`), manifests, collectors, observations/coverage/volume, live verification + Ollama `$ref` fix | Merged (`a385461`) | `ddd71f7` | `26e0b2b` | H-P4-T01..T09 + Ollama `$ref` (119/119 handles, live L40 I10 100% PASS) |
| H-P5 | H08, finish H11–H12: 14 type A history handles + all 36 catalog handles executable + Group I token counter | Merged (`28abfdf`) | `6e3111f` | `27df0be` | H-P5-T01..T15 + Group I `load_text_token_counter` + `history_gen` compat (141/141 handles, 732/732 repo, ruff + mypy green) |
| H-P6 | H13–H14: System install, rollback, receipts, reconcile/compensate, uninstall & re-add boundary | Merged (`0a71740`) | `d314df9` | `46e186d` | H-P6-T01..T12 + live `clean-probe` install/fault-rollback/reconcile/re-add/uninstall `0`-diff (157/157 handles, 765/765 repo, ruff + mypy green) |
| H-P7 | H15: End-to-end real-data acceptance (36-handle live ledger, H12 promotion, joint A/I/U/E checks) + Linux `procfs` SFTP fix + WAN inspection parallelization | Complete (awaiting Root merge) | `d82ebb76` | `group-H-docs` (H-P7) | H-P7-T01..T12 + live `clean-probe` 36/36 + `procfs` live verify + 0-diff restore (172/172 handles, 858 passed / 4 GPU-only skipped / 0 failed repo, ruff + mypy green) |

## Completed Phase History

### Phases H-P1–H-P6 (Merged `eb2e0c4`, `84b2c21`, `6ac1ce4`, `a385461`, `28abfdf`, `0a71740`)
- All 36 catalog handles (`14 A + 10 B + 12 insp.*`) fully implemented & executable through `HandleExecutor`; live H05 probe (`RD-005` `120 s`/`60 s`); live 17-`src` Telegraf `1.40.4-1` profiles & 4 MiB rotation (`journals/H/h07-profiles-report.md`); live L40 Ollama `v0.40.21` `$ref` inlining verified 9/9 PASS; real Group I GGUF token counters & `history_gen.py` dual-format reading verified; production `SystemToolkitInstaller` & `SystemServerRemover` directly conforming to `stackhand.app` protocols and verified live on `clean-probe` with `0`-diff rollback/uninstall and re-add boundary isolation.

### Phase H-P7 (2026-12-10, ready for merge at `d82ebb76b8dea932de0449dcb2ea912b6629e1e2`)
- **Implemented / Updated Modules (`stackhand/handles/` & `pytests/handles/`):**
  - `stackhand/handles/acceptance.py` (new) + `__init__.py`: `H15AcceptanceLedger`, `HandleVerificationEntry`, `H12PromotionRecord`, `toolkit_owned_file_inventory()` (33 canonical toolkit paths excluding `PROTECTED_PATHS`), `assert_no_ledger_secrets()`, check-ID constants separating `own_checks` (`H-P7-T01..T05, T12`) vs `joint_checks` (`H-P7-T06..T11`).
  - `stackhand/handles/ssh.py`: Fixed critical real-Linux `procfs`/`sysfs` (`st_size == 0` / `None`) SFTP bug in `HostSession.read_file` (pipelined `block_size=32768, max_requests=64` for `fstat_size > 0` and `max_bytes`; explicit 64 KiB chunked EOF loop for `st_size == 0` / `None` / `SFTPError`), added `asyncio.Lock` to `_ensure_sftp`, enabled `zlib@openssh.com` SSH compression.
  - `stackhand/handles/inspection.py`: Parallelized independent SFTP/SSH reads in `collect_scheduler_jobs`, `insp_backup_jobs`, and `insp_account_rights` to eliminate 30 s WAN timeout risk on real servers.
  - `pytests/handles/_ssh_fixture.py` & `pytests/handles/test_ssh.py`: Added `zero_size_stat_paths` virtual `procfs`/`sysfs` simulation and regression test `test_procfs_zero_st_size_chunked_sftp_read_and_handles` (102 KiB multi-chunk virtual file + `max_bytes` + `host.now_resources` + `insp.hardware`).
  - `pytests/handles/fixtures/h15_acceptance_ledger.json`: Sanitized live 36-handle verification ledger, 16 live non-GPU `Telegraf 1.40.4-1` JSONL samples, 33-path toolkit inventory, and formal H12 promotion (`promoted=True` for `host.log_errors`, `host.ssh_access`, `web.cert_expiry`); zero secrets, zero public IPs.
  - `pytests/handles/test_acceptance_h15.py`: 14 deterministic offline tests covering all `H-P7-T01`–`H-P7-T12`, Group A (`dispatch_turn`/`adispatch_turn`/`build_add_graph`/`build_work_graph`), Group I (`prepare_request`/`render_prepared_request`/`load_text_token_counter` on both `QWEN38_27B_PROFILE` and `QWEN36_35B_A3B_PROFILE`), Group U (`SessionManager`/`JournalStore`/`InstallCommitCoordinator`/`ServerDeletionService`), and Group E (`generate_synthetic_history` + `extract_replay_tool_record`).
- **Live End-to-End Acceptance on `clean-probe` (`journals/H/h15-acceptance-report.md`):**
  - Pre-install 12/12 `insp.*` under `evalbot` (0 host changes; live `procfs` confirmed in `insp.hardware`: `cpu_cores=2`, `mem_total_bytes=4101832704`).
  - Live install fault rollback (`/run/stackhand-toolkit-fault-after-config`) → `failed_clean`, 0 SQLite rows, `toolkit_absent=True`.
  - Live `Telegraf 1.40.4-1` (`host+web+docker`) install → `outcome="ready"`, 19 `new_write=True` records passing `validate_install_receipt` (U-P5), all 16/16 non-GPU live JSONL sources captured & parsed by `parse_observation_line` (GPU honestly `no-data-for-period`).
  - All 14 Type-A + 10 Type-B handles verified live under `evalbot` — including `host.now_resources` (`cpu_pct=1.26%`, `mem_pct=15.74%`, `mem_total_bytes=4101832704`, `top_processes=10`), `H-P7-T01..T05` live scenarios (incl. `host.ssh_access` returning canonical `infra/permission-denied` at `0600 50-cloud-init.conf` and `permitted` for `h15anna` at `644`), and live `H-P7-T10` fresh work chat (`build_work_graph` + `SessionManager` → real SSH/SFTP `HandleExecutor` → `extract_replay_tool_record`).
  - Live `SystemServerRemover.remove(...)` → `cleanup_outcome="cleaned"`, `residual=()`, plus spotless `clean-probe` restore (`compare_inventories` = `0` changes across all 6 categories, `verify_probe_access` = `12/12 + 12/12 + 3/3` PASS, 1714-byte E07 stub intact, `50-cloud-init.conf` back to `0600`).
- **Verification:** `pytests/handles`: **172 passed, 0 failed, 0 skipped**; full repo `pytests/` (merged with `main@307068b`): **858 passed, 4 skipped (L40 GPU-only `test_live_l40_prompts_a07.py`), 0 failed**; `ruff check`: clean; `mypy`: **Success: no issues found in 36 source files**; strictly `stackhand/handles/` + `pytests/handles/` touched; zero secrets/IPs.
- **Coder Hygiene:** Phase H-P7 coder (`7fdb17ca-952a-4a6e-a9d4-de67abc8c6c6`) terminated after verification.

# Group E — Plan Notes, Dependencies & Deferred Promises

## Completed Group E Roadmap (`E-F01` .. `E-F19`)
- **E-F01..E-F06:** Merged onto `main` (`E01`–`E16` complete, `canon-E-codex-judge` merged `main@3a059d0`).
- **E-F07..E-F09:** Merged onto `main` (`CP4-baseline` `E17`/`E18`, `E-F08` L40 prompt/catalog shootout leading to `A-10`, `canon-adr008-rd005` co-signed `APPROVED`, `E-F09` hygiene cleanup).
- **E-F10..E-F11:** Merged onto `main` (External Audit Findings #2 & #3 closed, `reconcile_chain_report_with_judge` across `infer`/`judge`/`recompute`, `e19-a10` `3/2/1` rebuilt package audited read-only `PASS` with `739/739` Group I `I-9` parity).
- **E-F12 (`RD-007` Official `3/2/1` Repeat Strategy):** Merged onto `main@e516c85` (`76dcd93` code + `2ac3c82` canon; `docs/evaluation/repeat-schedule-3-2-1.md`, `repeat_schedule.py`, equal-weight scoring, `r1_only_slice`, `extra_observations`, synced with Group I `I-10`).
- **E-F13 (`RD-008` Wave 1 — Ubuntu 24.04 Stand Compatibility + `RD-008` Canon Sync):** Merged onto `main@d22438f` (`ce49e90` code + `c490e80` canon; `22.04`+`24.04` OS gates, dynamic VPC `/20` NFS, dynamic `php-fpm` 8.1/8.3, per-topology `clean-probe` IP guard; 7 Group E canon docs first-pass `APPROVED`).
- **E-F14 (Group E Core Deliverables for `O-06` & `O-07` R1 Ledger + `OD-002`/`O-04` Alignment):** Merged onto `main@f13ebfd` (`95c93e7` code + `3b481c5` docs; all `O-06-T01..T10` & `O-07-T03/T04/T05/T09` strict gates + `OD-002` `SafeLogRecord` forward-compat).
- **E-F15 (`OD-002` Direct-Entry Runtime Wiring + Strict v2 `O-04` Pre-Reset Bundle Export & Full Offline Replay Runner):** Merged onto `main@da3d26a` (`e7477d8` code + `93d1073` docs; `15/15` `test_o04_strict_replay.py` + 0-diff CP-O2 pre-flight parity with `U-P12`).
- **E-F16 (`CP-O2 Peer Bug #2` — 3-Way GPU Parity Hotfix):** Merged onto `main@cc2dd3a` (`e97aa55` code + `1599ab9` docs; 18-case 3-way GPU parity `E==U==I` verified in CP-O2).
- **E-F17 (`CP-O2 Final Bug #6` — `run_system_i06_scenario` `manifest_extra` & Non-42/Zero-Seed Replay Parity):** Merged onto `main@9c3a05f` (`2626a37` code + `d2410df` docs; CP-O2 113/113 green).
- **E-F18 (Live `O-06` Hotfix at `110/489` — `bundle_anchors.json` `"entries"` + `--resume` backfill + `*ssh-key*` dict-key audit):** Merged onto `main@52ee7f4` (`1a52d89` code + `ce33b8c` docs; unblocked live `O-06` through `220/489`).
- **E-F19 (Live `O-06` Hardening & Strict Replay Fixes — `470d9c1`, Ready for merge):**
  - `E-F19a`: `InfrastructureOutageError` + `classify_infrastructure_outage` + `max_consecutive_infra_failures=2` (spotless `observations.jsonl`/`bundle_anchors.json`, zero false trips on legitimate timeouts).
  - `E-F19b`: `_ReplaySnapshotRecorder` capturing `work_initial`/`wait_prompt`/`add_initial` + receipts across `working_e2e`, `add_server_e2e`, `chains` (`>=10` fresh traces `matched` offline under `ReplayIsolationGuard` + `pytest-socket` + `pytest-httpx`).
  - `E-F19c`: diagnosed & fixed all 3 `key_order_or_formatting_diff` root causes (**`155/155`** live `node_isolate` bundles `matched` read-only, `O-04-T07` unchanged, 0 Group O changes needed, `--resume` 100% compatible with `runs/o06-qwen38-27b/manifest.json`).
  - Verified: **`386 passed, 1 skipped`** (`pytests/eval` + `pytests/observability`), **`1,089`** Python sibling tests 0 failures, **`ruff` clean**, hygiene clean.

## Post-Release Future Work & Active Watchpoints (Updated for `RD-008`)
- **P-E04 (Trigger: only if Root requests RD-002 canon sync in a future docs cycle):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via `canon-reviewer`.
- **P-E06 (Updated 2026-12-18 per `RD-008` — Observability Batch `O-06` & Release Gate):** Under `RD-008`, `3/2/1` (`489` runs on open frozen `0.5`, plus optional `--promote-to-3x`) is now the **single final profile** for both evaluation and release — **no separate `5×` release cycle is required** (`--repeat-schedule 5x` is retained strictly for backward compatibility). Mandatory release gates remain: full `3/2/1` on leader **`stackhand-qwen38-27b:q8`** (`O-06`), blocking `system` suite, toolkit install/rollback audit (`clean`/`residual`), Package-E self-check, exported R1 manual-verification ledger (`0/N` awaiting authors), and honest `partial` disclosure of the absent closed/holdout split in `0.5` until a separately versioned holdout package is agreed and added.
- **Upcoming Live Execution (`O-06` 489-Run Leader Cycle + `O-07` Evidence Handoff):** Upon Root's merge of `E-F15` and exclusive L40 + 6-VPS stand handoff, Group E is ready to run the strict `--o06-leader-only --repeat-schedule 3-2-1` cycle on `stackhand-qwen38-27b:q8` with live pre-reset strict v2 `O-04` bundles, TTFT + HW GPU attribution, Codex CLI judging, R1 full-key ledger export (`0/N` pending authors), `system` 40/40 canary, and clean stand restore audit, handing artifacts cleanly to Group O (`O-07`) & Group I (`I12`).
- **Worktree Hygiene Note for Root:** `coder-E/frontend/node_modules` needs `echarts` synced from `main` (Group U's newly merged `frontend/src/operator/EChartSvg.tsx`) so `pytests/app/test_openapi_ts.py` passes inside `coder-E` too.
- **Frozen v0.5 Dataset Generator Backlog:** Populate prior `history` on the 3 frozen generated leaves (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) in a future v0.6 dataset release (keeping v0.5 `dataset_hash` `a3774a04…` invariant).

## Closed Promises
- [x] **P-E01..P-E03, P-E05:** Closed & verified on `main`.

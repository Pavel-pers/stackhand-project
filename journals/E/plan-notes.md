# Group E — Plan Notes, Dependencies & Deferred Promises

## Completed Group E Roadmap (`E-F01` .. `E-F20`)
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
- **E-F19 (Live `O-06` Hardening & Strict Replay Fixes):** Merged onto `main@a4233a5` (`470d9c1` code + `b5da346` docs; Batch O CP-O3 closed with `489/489` live `runs/o06-qwen38-27b/` reconciled `2,801/2,801` by Group I `I-15`).
- **E-F20 (Closed Holdout E2E Dataset `tests_holdout/` + Full Holdout Execution, Replay, Release-Gate & Canon Sync — `aa064b7`, Ready for merge):**
  - Created `tests_holdout/` (`holdout-e2e-v1`, 8 realistic Russian SMB E2E scenarios × `3×` = 24 planned runs, `dataset_hash=a1711a85…`, `repeat_schedule_hash=a0acde84…`, `check_holdout_contamination ok=True`, frozen `tests/` 0-byte diff).
  - Implemented `stackhand/eval/holdout.py` (symmetric virtual + reversible live-stand setup with `assert_not_clean_probe`), `--split holdout|closed_holdout`, `--holdout-tests-dir`, `--holdout-run-dir`, `closed_split_status` in `release_gate.py`, and `_derive_replay_host_runtime_context` in `strict_replay.py`.
  - Verified offline: **`9/9`** `test_holdout_e2e.py` (all 8 scenarios E2E + strict `O-04` replay `matched`, `O-07` `PublicHoldoutOutcomeRow` firewall, Group I `extract_manifest_repeat_schedule` hash parity), **`402 passed, 1 skipped`** (`pytests/eval`+`pytests/observability`), **`1,104`** Python sibling tests 0 failures, **`ruff check stackhand pytests` clean**.
  - Synced `docs/evaluation/holdout-e2e.md` + 6 Group E canon/eval docs (independently reviewed `APPROVED`).

## Post-Release Future Work & Active Watchpoints (Updated for `E-F20` & `RD-008`)
- **P-E04 (Trigger: only if Root requests RD-002 canon sync in a future docs cycle):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via `canon-reviewer`.
- **P-E06 (Updated 2026-12-19 — Closed Holdout `holdout-e2e-v1` Live Run):** Once `E-F20` is merged on `main` and L40 GPU is provided, execute `stackhand-eval baseline --o06-leader-only --split holdout --repeat-schedule 3-2-1` (24 planned runs on `stackhand-qwen38-27b:q8` across the 5 stand VPSes) with strict pre-reset v2 `O-04` bundles, Codex CLI judging, R1 ledger export, clean `Stand I` restore audit, and `evaluate_release_canary(..., holdout_run_dir=...)` transitioning `closed_split_status` from `partial` to `complete`.
- **Multi-Variant Cartesian Applicability Polish (Trigger: next `recompute` polish pass if Root schedules):** Noted from Group I `I-15` (`o06_27b_reconciliation.md`): on 3 open `0.5` multi-variant leaves (`log-summary`, `03-too-many-servers`, `16-two-servers-composition`), disjoint variants apply to different metrics; restricting `build_expected_units_by_metric_from_plan` to applicable variant keys rather than leaf Cartesian expansion will close those 4 `None` vs observed-variant notes cleanly.
- **Worktree Hygiene Note for Root:** `coder-E/frontend/node_modules` lacks `echarts` types from `O-05` (`test_openapi_ts.py` only; 0 Python failures).
- **Frozen v0.5 Dataset Generator Backlog:** Populate prior `history` on the 3 frozen generated leaves (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) in a future v0.6 dataset release (keeping v0.5 `dataset_hash` `a3774a04…` invariant).

## Closed Promises
- [x] **P-E01..P-E03, P-E05:** Closed & verified on `main`.

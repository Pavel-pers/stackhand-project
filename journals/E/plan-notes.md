# Group E — Plan Notes, Dependencies & Deferred Promises

## Upcoming Phases & Cross-Group Dependencies
- **E-F02 (Merged `main@e710eb4`):**
  - All `F02-T01..T13` + E01 regressions verified green; notified Seniors A, H, U of `stackhand.eval.package` & v0.5 executable `tests/` on `main`.
- **Canon Update `canon-E-codex-judge` (Merged `main@3a059d0`):**
  - Root Decision `RD-001` reflected across all 10 Group E docs, audited & `APPROVED` by independent `canon-reviewer`.
- **E-F03 (Merged `main@f9ce38c`):**
  - All `F03-T01..T12` verified green (432/432 repo tests passing), live `codex exec` control pair & live Ollama `F03-T03` verified.
- **E-F04 (Merged `main@ad923dd`):**
  - All 6 stand VPSes (`bastion-svc`, `web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`) + `wg-stand` overlay provisioned & live-verified (`runs/e08-stand/manifest.json`, 6 clean Stand `I` `baselines/*-before.json`, `verify-stand-hosts.json`, `srv-1c-seed-audit/`, `verification-report.json` `overall_ok: true`; `clean-probe` untouched).
  - **Deferred Watchpoint `P-E05` (Trigger: Group H `H-P5`/`H-P6` merges — `H-P4` landed at `main@a385461`!):**
    - `H-P4` (`main@a385461`) already verified `stackhand.eval.history_gen.generate_synthetic_history` through `parse_observation_stream` with 0 errors and added live `Telegraf 1.40.4-1` samples in `pytests/handles/fixtures/h07_live_samples.json` (noting empirical archive naming `<src>.<YYYY-MM-DD>-<unix>.jsonl` via `stackhand.handles.is_archive_filename_for_src` and `tags.kind="snapshot"` for `jobs`/`backup_files`, both supported seamlessly by `H-P5`!).
    - Remaining in `P-E05` (close in `E-F06` once `H-P5`/`H-P6` land): run live Stand `I -> M` Telegraf install + live `F04-T03` `host.auth_events` / `F04-T04` Chain #4 H13+`host.backup_files` / `F04-T05` live H13 rollback legs, and cross-check `history_gen.py` against `h07_live_samples.json`.
- **E-F05 (Merged `main@28abfdf`):**
  - All `F05-T01..T11` verified green (724/724 full repo tests passing), live `srv-1c`/L40 Ollama/L40 Phoenix/Codex + stand-free replay verified (`runs/e-f05-live-replay/`).
- **E-F06 (COMPLETE — `74b2849`, awaiting Root merge & CP3 sign-off):**
  - All 21 acceptance checks (`F06-T01..T21`) verified green (**786/786 full repo tests passing**, `ruff check` clean).
  - `E11`: 40/40 applicable `system` variants PASS (`0` failed, `0` incomplete; `candidate_denominator=0`, `scripted_model_turns=241`); real `H13`/`H14` wired (`manifest_version="1"` + `manifest_to_install_spec`).
  - `E13`: all 7 chains (8/8 variants + separate `decline` button) PASS, plus `F06-T17` memory & `F06-T19` real `h07_live_samples.json` + 3 new handles + 12 H12 cards.
  - `E15`: baseline admitted (`admitted=true, coverage_status="full", release_blocked=false`); live CP3 admission + 8-verdict Codex CLI `judge-spot-check.md` saved in `runs/e-f06-admission/` (`recompute_reproducible_summary` 100% match, `assert_no_secrets` PASS).
  - **Action item before `E-F07`:** Resolve live DigitalOcean `/etc/ssh/sshd_config.d/50-cloud-init.conf` (`0600 root:root`) permission finding for `evalbot` `host.ssh_access` on stand VPSes (flagged to Root & Senior H).
- **E-F07 (Next & Final — E17, E18: Comparable Baseline Cycles on L40, Joint `I12`/ADR 008 & Release Canary):**
  - Uses `E-F06` admitted minimum portion + `stackhand.inference.baseline` (`I-6` Part 1) + `models/inference/stand_reports/` (`I-5`) + `RD-001` Codex judge + `RD-003` `$0.50/h` + `RD-006` (`stackhand-qwen38-27b:q8` primary canonical candidate + authorized `RENDERER qwen3.8` single-variable `q8-r38` test or diagnostic comparison).
  - Coordinate with Senior I (`I-6` Part 2 / `I12`) and Root Agent on exact CP4 baseline scope, repeat count (scaling toward 5 repeats within time budget), and ADR 008 record.

## Active Promises / Watchpoints
- [x] **P-E01 (Closed 2026-12-10 in `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned by Root; live `F01-T06` & `F01-T07` verified green (`runs/e07-clean-probe/*`).
- [x] **P-E02 (Closed 2026-12-10 upon `E-F01` merge):** Sent full `clean-probe` handoff details (`runs/e07-clean-probe/`, canonical key paths, `stackhand.eval.probe_host` API/CLI) to Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`) unblocking `H-P3` (`H05`) & `H07`.
- [x] **P-E03 (Closed 2026-12-10 at `main@3a059d0`):** Canon update branch `canon-E-codex-judge` (`204eaa3`) independently reviewed (`APPROVED`) and merged into `main`.
- [ ] **P-E04 (Trigger: before E-F04 start):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via canon review.

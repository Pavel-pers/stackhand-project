# Group O — Plan Notes & Promises

## Status: ALL 7 PHASES (`O-01..O-07`, 77/77 checks) + `CP-O1` + `CP-O2` + LIVE `O-06`/`O-07` COMPLETE (2026-12-19)

- **`O-01..O-03` (`CP-O1`, 35/35 offline + live Phoenix `22.3.0` + 4-role `O-02-T09` live TTFT):** COMPLETE & merged (`bd49dfb`, `o02_t09_live_ttft_report.json`, `O-Hotfix-1` `0fb9e23`, `O-Hotfix-3` `7d3c2f3`, `O-Hotfix-4` `7cbdf6b`).
- **`O-04 || O-05` (`CP-O2`, strict v2 offline replay + `/operator` ECharts SVG dashboard + live `4/4` stage & `155/155` `node_isolate` replay):** COMPLETE & merged (`f63fda8`, `bce1fe3`, `o04-o05-live-verification.json`, `U-P12..U-P16`, `E-F15..E-F19`).
- **`O-06` (Live 489-run `Qwen3.8-27B` `3/2/1` leader eval + `40/40` `system` + live `clean-probe` + `5/5` `Stand I` cleanup + independent `I12` `2,801/2,801` reconciliation):** COMPLETE on open `0.5` (`489/489`, `pending_judge=0`, single digest `fc2c2411…`, TTFT `99.91%`, GPU `11.72h / $5.86`).
- **`O-07` (Live failure bundle + 3 Google SRE postmortems + reproducible `docs/design_doc.md` §9.4–9.5 + `docs/canon/{decisions,traceability}.md`):** COMPLETE (`group-O-code@5894c6d`, `333` docs / `912` facts / `3` postmortems, `verify_rendered_o07_bundle ok=True`, `0` leaks, `672/672` links valid, `153 passed, 1 skipped`).

## Remaining Explicit Open Items & Triggers (Out-of-Band / Future Releases)
1. **R1 Human Manual Verification (`0/137`):** Trigger — project authors review `runs/o06-qwen38-27b/judge-spot-check-r1.{json,md}` (`137/137` exported, `all_have_facts_and_reply=true`, non-blocking per `RD-008`) and re-run `audit_r1_manual_verification_by_key` to flip `acceptance_status` from `OPEN_INCOMPLETE` to `COMPLETE`.
2. **Closed / Holdout Split (absent in `0.5`):** Trigger — when owners supply or approve an independent closed/holdout slice, register its separate manifest & repeat map (`O-06-T02`) and run `stackhand-qwen38-27b:q8` before closing `open/partial` holdout coverage.
3. **Dataset `v0.6` Fixture Fixes (`INC-O06-002` + `orch-clarify-C`):** Trigger — Group E opens `v0.6` (never mutating frozen `0.5`!), populating full `readme.md` numeric tables into `fixtures/input*.json` across the `11/16` `orchestrator/report/*` cases (`fixture-readme-parity-guard`), adding prior `infra` link for `03-c-connection-timeout` / `04-c-ssh-key-rejected`, and verifying `chain/03` runner-timeout cancellation + partial O-04/GPU bundle export (`INC-O06-001`).
4. **Release Sign-Off & §8.2 Next Experiment:** Trigger — project authors review the `4` §3.1 alerts (`cur-conflict`, `e2e`, `insp-clarify`, `orch-clarify-A`, `auto_rollback=False`), merge `system-suite-report.json` (`40/40 PASS`) into the final combined release canary bundle, and approve next §8.2 iteration (e.g., `constrained_decoding` for `fmt-json`/`fmt-schema ≥ 99%`).

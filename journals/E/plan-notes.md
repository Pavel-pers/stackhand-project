# Group E — Plan Notes, Dependencies & Deferred Promises

## Completed Group E Roadmap (`E-F01` .. `E-F07` Baseline)
- **E-F01 (Merged `main@fab4475`):** `E01` (`0.4.1` inventory/generator) + `E07` (`clean-probe` live verification & Group H handoff).
- **Canon Update `canon-E-codex-judge` (Merged `main@3a059d0`):** `RD-001` `codex exec` stand-side judge across 10 Group E docs, `APPROVED` by `canon-reviewer`.
- **E-F02 (Merged `main@e710eb4`):** `E02`–`E04` executable v0.5 dataset (`203` leaves / `290` variants) + `stackhand.eval.package`.
- **E-F03 (Merged `main@f9ce38c`):** `E05` CLI, `E06` Codex CLI judge (live control pair), `E12` RB/Q18/format/composite scoring, wired to real `A-02`, `I-3`, `I-4`.
- **E-F04 (Merged `main@ad923dd`):** `E08`–`E10` 6-VPS stand + `wg-stand` overlay live-verified (`runs/e08-stand/`, `clean-probe` programmatically forbidden).
- **E-F05 (Merged `main@28abfdf`):** `E16` reproducible results/recompute/compare + `E14` stand-free replay & live Phoenix correlation (`runs/e-f05-live-replay/`).
- **E-F06 (Merged `main@3689941` / `8364c94`):** `E11` 40/40 `system`, `E13` 7 chains (8/8 variants), `E15` CP3 admission (`runs/e-f06-admission/`, 8/8 Root manual audit PASS).
- **E-F07 Baseline (`2446ead`, Ready for `CP4-baseline` merge):**
  - `E17`: Live paired Repeat-1 runs on L40 (`100%` HW GPU `nvidia_smi_l40_100ms`, `$0.50/h` `RD-003`): `runs/e17-qwen36-35b-a3b-r38/` (`215/215` R1, `$0.7791`, Root audit `133/133` PASS) & `runs/e17-qwen38-27b/` (`60/215` whole-leaf R1 across all 4 roles & all 22 primary metrics + `#1` live `add_server_e2e`, `$0.3520`, Root audit `33/33` PASS), plus `runs/e17-r1-comparison-qwen38-vs-qwen36.json` & `runs/e17-stand-cleanup-audit.json` (`6/6` clean `Stand I`).
  - `E18`: `runs/e18-release/{adr008-evidence,kt4-budgets,next-experiment}.{json,md}` (`decision_status="pending_authors"`, `1,060/1,060` KT-4 role budget calls, `3` single-factor §8.2 options) + `runs/e18-canary/` (`40/40` `system`, `34`-path Group H `clean`/`residual` gate, separate Package-E regression self-check PASS).
  - Full repo verification: **895 passed, 4 skipped, 0 failed** (`142/142` `pytests/eval/`), `ruff` clean, `23/23` `runs/` files `0` secrets & `0` DO/GPU public IPs (`7.36 MB` gz).

## Upcoming Post-`CP4-baseline` Coordination (`18:00–20:00 MSK` Extended Window)
1. **Joint `I12` + Audited ADR 008 Canon Co-Sign (`Senior I` + `Senior E` + `Root`):**
   - Review & co-sign Group I's `I-6 Part 2b` (`I12` + `docs/canon/decisions.md` ADR 008 + `RD-005`) once `E-F07` merges to `main`.
   - When Root/authors finalize the ADR 008 decision, stamp it into `runs/e18-release/adr008-evidence.json` / `summary.json` via `record_author_decision` if requested.
2. **Post-Baseline Prompt/Handle Tuning Screening & Final Re-Eval (`runs/exp-*`, `18:10–19:30 MSK`):**
   - Coordinate with Senior A (prompt tuning) and Senior H (handle descriptions) to run fast targeted screenings and a clean before/after re-eval cycle (`runs/exp-*`) using the same `stackhand-eval` runner & identical seeds, reporting honest deltas vs `CP4-baseline` (without modifying `tests/` hashes).
3. **Known Frozen v0.5 Dataset Finding (Post-CP4 Generator Backlog, DO NOT mutate during CP4):**
   - 3 generated leaves (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) have empty `"history": []` in `tests/` `input.json`; left frozen in CP4 to keep `test_hash` invariant and documented transparently in `adr008-evidence.md`.

## Active Promises / Watchpoints
- [x] **P-E01 (Closed `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned & verified (`runs/e07-clean-probe/*`).
- [x] **P-E02 (Closed `E-F01`):** Handed off `clean-probe` to Group H (`H-P3`..`H-P7` complete).
- [x] **P-E03 (Closed `main@3a059d0`):** Canon update `canon-E-codex-judge` (`RD-001`) audited & merged.
- [x] **P-E05 (Closed `E-F06` / `E-F07`):** Real `H-P5` (36 handles), `H-P6` (`H13`/`H14`), `H-P7` (`34`-path `toolkit_owned_file_inventory`), and live `50-cloud-init.conf` `0644` + `judge-orch-report` server passport closed and verified.
- [ ] **P-E04 (Trigger: only if Root requests RD-002 canon sync alongside ADR 008):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via `canon-reviewer`.
- [ ] **P-E06 (Trigger: post-ADR-008 full release sign-off):** Complete remaining repeats (`r=2..5`, `coverage_status="partial" -> "full"`) & post-ADR-008 model canary when authors schedule full 5-repeat budget.

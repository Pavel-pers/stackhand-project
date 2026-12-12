# Group E — Plan Notes, Dependencies & Deferred Promises

## Completed Group E Roadmap (`E-F01` .. `E-F11`)
- **E-F01..E-F06:** Merged onto `main` (`E01`–`E16` complete, `canon-E-codex-judge` merged `main@3a059d0`).
- **E-F07 Baseline (Merged `main@18c0867` / `CP4-baseline`):** Live paired `E17` Repeat-1 (`runs/e17-*`, Root manual audits `133/133` + `33/33` PASS) + `E18` (`runs/e18-release/`, `runs/e18-canary/` `40/40` `system`) + independent Group I `I12` cross-audit (`440/440` checks matched with `0` discrepancies, `1,060/1,060` zero token drift).
- **E-F08 (Merged `main@17a1452`):** Fixed `E-BUG-6`/`E-BUG-5`, added `--screening-slice` (`20` leaves / `24` variants), executed 5-run live L40 shootout (`runs/exp-screening-comparison.{json,md}`), leading directly to `A-10` promotion of `cand_3_compact_zeroshot` + 3 `cand_2_grounded` rules into `stackhand/agents/prompts/*.md`.
- **Joint ADR 008 & `RD-005` Canon (`canon-adr008-rd005`, Co-Signed `APPROVED` & Merged `main@9f3280d`):** Recorded empirical `H05`/`RD-005` (`120 s` / `60 s`), `I10`–`I12`, `E17`–`E18`, and §8.2 screening evidence cleanly in `docs/canon/decisions.md` and `docs/canon/traceability.md`.
- **E-F09 Hygiene Wave (Merged `main@24ec9b3`):** 0 hardcoded `/Users/ppers` paths, 0 raw `mkdtemp()` leaks (12/12 auto-reclaimed), safe `asyncssh` `_as_text`, 3 dead symbols removed, mtime/size-cached `load_forbidden_public_ip_map`.
- **E-F10 External Audit Fix Wave (Merged `main@bae122f`):** Finding #2 (`chains_runner.py` + `admission.py` mandatory judge gating) & Finding #3 (`history_gen.py` `SOURCES_BY_NAME` & 168/168 real Telegraf 1.40 parity) closed; Senior S Wave 2 aligned cleanly.
- **E-F11 Baseline Chain Judge Reconciliation (`1b7fef1`, Ready for merge):**
  - Pure shared `reconcile_chain_report_with_judge` (`results.py`) wired into `build_chains_executor` (`--phase infer`), `baseline_cycle.py` (`--phase judge`), and `ingest_observations`/`recompute_reproducible_summary`, with explicit `"turn"` & `"mandatory"` metadata, `chain/07` T3 confirm-card fix, and backward-compatible fallback for already-recorded `observations.jsonl` (`e19-a10-*`).
  - Verified: **`175/175` `pytests/eval`**, **`1,115/1,115` full repo `pytests/` (`5 skipped`)**, **`ruff` clean**.

## Post-Release Future Work (Explicitly Scoped Outside CP4)
- **P-E04 (Trigger: only if Root requests RD-002 canon sync in a future docs cycle):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via `canon-reviewer`.
- **P-E06 (Trigger: post-ADR-008 full 5-repeat author budget):** Complete remaining repeats (`r=2..5`, `1,075/1,075` per candidate) and post-ADR-008 full-model release canary once authors record their formal ADR 008 model choice.
- **Frozen v0.5 Dataset Generator Backlog (Post-CP4):** Populate prior `history` on the 3 frozen generated leaves (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) in a future v0.6 dataset release (never mid-CP4 so `test_hash` stays invariant).

## Closed Promises
- [x] **P-E01..P-E03, P-E05:** Closed & verified on `main`.

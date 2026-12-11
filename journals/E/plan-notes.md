# Group E — Plan Notes, Dependencies & Deferred Promises

## Completed Group E Roadmap (`E-F01` .. `E-F10`)
- **E-F01..E-F06:** Merged onto `main` (`E01`–`E16` complete, `canon-E-codex-judge` merged `main@3a059d0`).
- **E-F07 Baseline (Merged `main@18c0867` / `CP4-baseline`):** Live paired `E17` Repeat-1 (`runs/e17-*`, Root manual audits `133/133` + `33/33` PASS) + `E18` (`runs/e18-release/`, `runs/e18-canary/` `40/40` `system`) + independent Group I `I12` cross-audit (`440/440` checks matched with `0` discrepancies, `1,060/1,060` zero token drift).
- **E-F08 (Merged `main@17a1452`):** Fixed `E-BUG-6`/`E-BUG-5`, added `--screening-slice` (`20` leaves / `24` variants), executed 5-run live L40 shootout (`runs/exp-screening-comparison.{json,md}`), leading directly to `A-10` promotion of `cand_3_compact_zeroshot` + 3 `cand_2_grounded` rules into `stackhand/agents/prompts/*.md`.
- **Joint ADR 008 & `RD-005` Canon (`canon-adr008-rd005`, Co-Signed `APPROVED` & Merged `main@9f3280d`):** Recorded empirical `H05`/`RD-005` (`120 s` / `60 s`), `I10`–`I12`, `E17`–`E18`, and §8.2 screening evidence cleanly in `docs/canon/decisions.md` and `docs/canon/traceability.md`.
- **E-F09 Hygiene Wave (Merged `main@24ec9b3`):** 0 hardcoded `/Users/ppers` paths, 0 raw `mkdtemp()` leaks (12/12 auto-reclaimed), safe `asyncssh` `_as_text`, 3 dead symbols removed, mtime/size-cached `load_forbidden_public_ip_map`.
- **E-F10 External Audit Fix Wave (`5c85eb8`, Ready for merge):**
  - **Finding #2 closed:** Shared `_aggregate_chain_turns` gates all 6 `RB + LLM-judge` chains (`chain/01,02,04,05,06[A/B],07`; `chain/03` RB-only), `run_new_handles_verification`, and `evaluate_baseline_admission` (`fail > incomplete > pass`; live without judge -> `incomplete`).
  - **Finding #3 closed:** `history_gen.py` single source of truth via `SOURCES_BY_NAME` (`SNAPSHOT_SOURCES` exported), **168/168** real `h05-clean-probe` Telegraf + **33/33** `h07_live_samples` PASS, all 17 synthetic sources pass E validator + H parser/readiness + all 14 `HandleExecutor` Type-A handles.
  - Verified: **`172/172` `pytests/eval`**, **`260/260` `H-P12` + E parity**, **`ruff` clean**.

## Cross-Group Handoff Note (Senior S Wave 2)
- `stackhand/sandbox/history_builder.py:889-911` (`jobs`) and `979-1015` (`backup_files`) still emit legacy `tags.kind="metric"` per-row format, causing 16 expected failures in `pytests/sandbox/` once `history_gen.py` enforces canonical Group H v1 `tags.kind="snapshot"`. Senior S Wave 2 will align `history_builder.py` directly against `SNAPSHOT_SOURCES` / canonical v1 snapshot format (coordinate simultaneous or sequential E + S merge via Root).

## Post-Release Future Work (Explicitly Scoped Outside CP4)
- **P-E04 (Trigger: only if Root requests RD-002 canon sync in a future docs cycle):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via `canon-reviewer`.
- **P-E06 (Trigger: post-ADR-008 full 5-repeat author budget):** Complete remaining `155/215` R1 leaves for `qwen38-27b`, repeats `2..5` (`1,075/1,075` per candidate), full 5-repeat verification of `A-10` promoted prompts, and post-ADR-008 full-model release canary once authors record their formal ADR 008 model choice.
- **Frozen v0.5 Dataset Generator Backlog (Post-CP4):** Populate prior `history` on the 3 frozen generated leaves (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) in a future v0.6 dataset release (never mid-CP4 so `test_hash` stays invariant).

## Closed Promises
- [x] **P-E01..P-E03, P-E05:** Closed & verified on `main`.

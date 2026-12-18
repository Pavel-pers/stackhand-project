# Group E — Plan Notes, Dependencies & Deferred Promises

## Completed Group E Roadmap (`E-F01` .. `E-F12`)
- **E-F01..E-F06:** Merged onto `main` (`E01`–`E16` complete, `canon-E-codex-judge` merged `main@3a059d0`).
- **E-F07..E-F09:** Merged onto `main` (`CP4-baseline` `E17`/`E18`, `E-F08` L40 prompt/catalog shootout leading to `A-10`, `canon-adr008-rd005` co-signed `APPROVED`, `E-F09` hygiene cleanup).
- **E-F10..E-F11:** Merged onto `main` (External Audit Findings #2 & #3 closed, `reconcile_chain_report_with_judge` across `infer`/`judge`/`recompute`, `e19-a10` `3/2/1` rebuilt package audited read-only `PASS` with `739/739` Group I `I-9` parity).
- **E-F12 (`RD-007` Official `3/2/1` Repeat Strategy — `76dcd93` code + `group-E-docs` canon, Ready for merge):**
  - **Part 1 Canon (`APPROVED` by independent read-only reviewer):** created `docs/evaluation/repeat-schedule-3-2-1.md` (exact 154 tests / 215 variants / 489 runs) and updated 7 Group E canon/eval docs (`architecture/evaluation.md`, `contracts/eval-results.md`, `design/scoring.md`, `design/runner.md`, `evaluation/eval-catalog.md`, `evaluation/README.md`, `canon/README.md`) with `0` `/Users/` leaks and `0` broken links.
  - **Part 2 Code (`76dcd93`):** `stackhand/eval/repeat_schedule.py`, CLI `--repeat-schedule {5x,3-2-1}` (default `5x`) + `--promote-to-3x` (`521` runs), 7 pre-start manifest fields + `--resume` drift guard, `equal_weight_metrics`, `r1_only_slice`, `extra_observations` strict isolation, unified `3-2-1` vs `5x` `compare`; **`181/181` `pytests/eval`**, **`220/220` `pytests/inference`**, **`1,123/1,123` full repo `pytests/` (`6 skipped`)**, **`ruff` clean**.
  - **Cross-Group Sync:** Exact locked contract & `decode_manifest_repeats_by_test_id` / `hash:` key-escaping detail shared with Senior I for parallel Wave `I-10`.

## Post-Release Future Work & Active Watchpoints (Updated for `RD-008`)
- **P-E04 (Trigger: only if Root requests RD-002 canon sync in a future docs cycle):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via `canon-reviewer`.
- **P-E06 (Updated 2026-12-18 per `RD-008` — Observability Batch `O-06` & Release Gate):** Under `RD-008`, `3/2/1` (`489` runs on open frozen `0.5`, plus optional `--promote-to-3x`) is now the **single final profile** for both evaluation and release — **no separate `5×` release cycle is required** (`--repeat-schedule 5x` is retained strictly for backward compatibility). Mandatory release gates remain: full `3/2/1` on leader **`stackhand-qwen38-27b:q8`** (`O-06`), blocking `system` suite, toolkit install/rollback audit (`clean`/`residual`), Package-E self-check, exported R1 manual-verification ledger (`0/N` awaiting authors), and honest `partial` disclosure of the absent closed/holdout split in `0.5` until a separately versioned holdout package is agreed and added.
- **Upcoming Group O Coordination (`O-01..O-06`):** Next wave will wire `O-01` item 3 direct-entry `node-isolate`/`system` technical root, `O-04` strict bundle & replay, and `O-06` strict checks (`scoring.py` `model_dispatch_validations`, custom holdout repeat-schedule registry, strict `recompute` plan/fact conflict isolation).
- **Frozen v0.5 Dataset Generator Backlog:** Populate prior `history` on the 3 frozen generated leaves (`clarify/03-c-connection-timeout`, `clarify/04-c-ssh-key-rejected`, `delegated/11-cafe-by-address`) in a future v0.6 dataset release (keeping v0.5 `dataset_hash` `a3774a04…` invariant).

## Closed Promises
- [x] **P-E01..P-E03, P-E05:** Closed & verified on `main`.

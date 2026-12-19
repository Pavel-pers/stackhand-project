# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Status Summary
- **ALL Group I Waves (`I-1..I-15`) 100% COMPLETE!** (`303/303` in `pytests/inference/` [0 skips], `ruff` & `mypy` 0 errors across 36 files, `ZERO-LEAK OK`; live `O-02-T09` TTFT closed `100%` [`run_id=7d0b824dc2`], and completed live `489/489` `O-06` leader run `runs/o06-qwen38-27b/` independently reconciled **`2,801/2,801` matched, `0` unexplained discrepancies**, `2,156/2,156` exact token parity, `2,156/2,158` live server TTFT parity, dual-view Invariant 6 GPU honesty!).

## Remaining Watchpoints (Post-O-06 Author Sign-Off & O-07)
1. **Author Governance Gates (Transparently Surfaced, Non-Group-I):** R1 manual judge spot-check (`0/137`, awaiting project authors), explicit project-author release decision (`auto_rollback=False`), and open holdout split gap in frozen `0.5` (`RD-008`).
2. **Optional Group E Follow-Up (Documented in `o06_27b_reconciliation.{json,md}`):** Leaf-level Cartesian variant-metric expansion on 3 multi-variant leaves (`log-summary`, `03-too-many-servers`, `16-two-servers-composition`) marks passing repeats `incomplete` in `summary.json` when disjoint variants test different metrics; Group I reported both views transparently (`0` arithmetic discrepancies).
3. **Worktree Note:** `coder-I/frontend/node_modules` lacks `echarts` (added in `O-05`) if full-repo TypeScript compile test is run inside `coder-I`.

## Closed Watchpoints
- [x] `I-1..I-14` (incl. live `I-12b` `O-02-T09`) — ALL CLOSED & MERGED (`main@433d772`).
- [x] `I-15` (Independent `I12` reconciliation of completed `489/489` `runs/o06-qwen38-27b/`: `o06_reconciliation.py`, persisted sanitized `o06_27b_reconciliation.{json,md}` + README upsert, `2,801/2,801` matched with `0` unexplained discrepancies, `2,156/2,156` exact token parity, `2,156/2,158` live server TTFT parity, dual-view Invariant 6 GPU honesty, `303/303` `pytests/inference/`) — **CLOSED (`3adc3a7`, ready for merge)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

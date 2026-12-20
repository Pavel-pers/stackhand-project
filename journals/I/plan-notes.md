# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Status Summary
- **ALL Group I Waves (`I-1..I-16`) 100% COMPLETE!** (`308/308` in `pytests/inference/` [0 skips], `ruff` & `mypy` 0 errors across 36 files, `ZERO-LEAK OK`; live `O-02-T09` TTFT closed `100%` [`run_id=7d0b824dc2`]; open `489/489` `O-06` reconciled **`2,801/2,801` matched, `0` unexplained**; closed holdout `24/24` `O-06` reconciled **`529/529` matched across 13 sections, `0` unexplained**, `219/219` exact token/TTFT/HW-GPU/wire parity, `0` holdout prose leaks!).

## Remaining Watchpoints (Post-O-06 Author Sign-Off)
1. **Author Governance Gates (Transparently Surfaced, Non-Group-I):** R1 manual judge spot-check (open & holdout) and explicit project-author release decision (`auto_rollback=False`).
2. **Optional Group E Follow-Up (Documented in `o06_27b_reconciliation.{json,md}`):** Leaf-level Cartesian variant-metric expansion on 3 multi-variant leaves (`log-summary`, `03-too-many-servers`, `16-two-servers-composition`) in open `0.5` `summary.json`.
3. **Worktree Note:** `coder-I/frontend/node_modules` lacks `echarts` (added in `O-05`) if full-repo TypeScript compile test is run inside `coder-I`.

## Closed Watchpoints
- [x] `I-1..I-15` (incl. live `O-02-T09` & open `489/489` `O-06` `I12` reconciliation) — ALL CLOSED & MERGED (`main@87a3c73`).
- [x] `I-16` (Independent `I12` closed-holdout reconciliation of `24/24` `runs/o06-holdout-qwen38-27b/`: `o06_27b_holdout_reconciliation.{json,md}` + README upsert, `529/529` matched across 13 sections with `0` unexplained discrepancies, `219/219` exact token/TTFT/HW-GPU/bundle-wire parity, `assert_closed_holdout_report_sanitized` `ZERO-LEAK OK` across 968 prose snippets & 16 public IPs, `308/308` `pytests/inference/`) — **CLOSED (`c22c164`, ready for merge)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

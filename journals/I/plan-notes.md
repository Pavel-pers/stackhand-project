# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Status Summary
- **ALL Group I Waves (`I-1..I-14`, including live `I-12b` `O-02-T09`) 100% COMPLETE!** (`290/290` in `pytests/inference/` [0 skips], `ruff` & `mypy` 0 errors across 34 files, `CLEAN` zero-leak scan; `O-02-T09` live stand TTFT closed 100% on replacement L40 `Ollama 0.40.21` + `Phoenix 22.3.0` with persisted `o02_t09_live_ttft_report.{json,md}`!).

## Remaining Watchpoints (Post-Live `O-06` Eval)
1. **Group O `O-06` Leader `3/2/1` Eval & `I12` Audit:** Ready to run full `stackhand.inference.baseline` reconciliation & hardware GPU audit on the live 489-run `O-06` leader `stackhand-qwen38-27b:q8` cycle once Group E/O finishes execution.
2. **Worktree Note:** `coder-I/frontend/node_modules` lacks `echarts` (added in `O-05`) if full-repo TypeScript compile test is run inside `coder-I`.

## Closed Watchpoints
- [x] `I-1..I-14` — ALL CLOSED & MERGED (`main@f5b83c8`).
- [x] `I-12b` (`O-02-T09` live 4-role TTFT capture `run_id=7d0b824dc2` on replacement L40 `Ollama 0.40.21` + `Phoenix 22.3.0`: 4/4 roles positive TTFT + exact parity, 4/4 live fault-injection modes, 4/4 Phoenix spans indexed, persisted `o02_t09_live_ttft_report.{json,md}` + offline gate `290/290`) — **CLOSED (`ff789ca`, ready for merge)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

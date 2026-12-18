# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Status Summary
- **Waves `I-1..I-14` COMPLETE!** (`289/289` in `pytests/inference/` [0 skips], `225/225` in `pytests/eval/` [0 skips], `ruff` & `mypy` 0 errors across 34 files, `CLEAN (0 leaks)`; merged cleanly atop `main@2d6a76d`; CP-O2 Peer Bug #1 fixed and verified against real `build_reproducible_manifest` across all 154 v0.5 leaves!).

## Active & Upcoming Triggers (`RD-008` Observability Batch)
1. **Wave `I-12b` — Clean Live Run 2 Capture (`O-02-T09` Persisted Report, ~23:00 MSK):** Trigger: Root confirms replacement L40 VM & Phoenix tunnel (`127.0.0.1:11434` + `127.0.0.1:6006`) are online. Action: launch a fresh coder to run `LANGSMITH_TRACING=false uv run --no-sync python -m stackhand.inference.o02_t09_live` (~90s), persist sanitized `models/inference/stand_reports/o02_t09_live_ttft_report.{json,md}` + `<!-- O02_T09_LIVE_TTFT_SECTION -->` in `README.md`, and add the persisted-artifact assertion test in `pytests/inference/test_o02_t09_live.py`!
2. **Worktree Note:** `coder-I/frontend/node_modules` lacks `echarts` (added in `O-05`), causing `test_u_p2_t16_openapi_regen_typescript_compile_and_protocol_examples` to fail in `coder-I` only; noted to Root for worktree `node_modules` APFS re-clone if needed.
3. **Group O `O-06` Leader `3/2/1` Eval & `I12` Audit:** Ready to run full `O-06` `I12` reconciliation once the leader `3/2/1` cycle finishes.

## Closed Watchpoints
- [x] `I-1..I-13` — ALL CLOSED & MERGED (`main@2d6a76d`).
- [x] `I-14` (`CP-O2 Peer Bug #1` hotfix in `validate_strict_manifest_schedule_and_params` + real `build_reproducible_manifest` cross-group regression tests, `289/289` `pytests/inference`, `225/225` `pytests/eval`) — **CLOSED (`50b245e`, ready for merge)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

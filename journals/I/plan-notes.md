# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Status Summary
- **Waves `I-1..I-12a` COMPLETE!** (`260/260` in `pytests/inference/` [0 skips], `1,231 passed` full repo [0 failed], `ruff` & `mypy` 0 errors across 33 files; Group I `RD-008` canon merged & `APPROVED`; `o02_t09_live.py` runner committed `ab92891` with `ZERO_LEAK_VERIFIED`; Live Run 1 empirically proved 4/4 roles + 4/4 live fault-injection modes on patched Ollama `0.40.21`).

## Active & Upcoming Triggers (`RD-008` Observability Batch)
1. **Wave `I-12b` — Clean Live Run 2 Capture (`O-02-T09` Persisted Report):** Trigger: Root confirms L40 VM & Phoenix tunnel (`127.0.0.1:11434` + `127.0.0.1:6006`) are restored after the 18:03:54Z upstream outage. Action: launch a fresh coder to run `LANGSMITH_TRACING=false uv run --no-sync python -m stackhand.inference.o02_t09_live` (~90s), persist sanitized `models/inference/stand_reports/o02_t09_live_ttft_report.{json,md}` + `<!-- O02_T09_LIVE_TTFT_SECTION -->` in `README.md`, and add the persisted-artifact assertion test in `pytests/inference/test_o02_t09_live.py`!
2. **Phoenix Lookup Consolidation (`01c` / `01.7`):** Group O's `stackhand/observability/phoenix.py` (`fetch_phoenix_trace_spans` / `verify_span_tree`) is now merged on `main@8dfd00b`; `i11_runner.py` / `o02_t09_live.py` can optionally delegate to it when directed.
3. **Group O `O-06` Leader `3/2/1` Eval & `I12` Audit:** Ready to run `stackhand.inference.baseline` reconciliation & hardware GPU audit on the `O-06` leader `stackhand-qwen38-27b:q8` `3/2/1` cycle once completed.

## Closed Watchpoints
- [x] `I-1..I-11` — ALL CLOSED & MERGED (`main@8d78028`).
- [x] `I-12a` (`O-02-T09` reusable live runner `o02_t09_live.py` + 9 offline tests + Live Run 1 empirical verification, zero fabricated Run 2 artifacts) — **CLOSED (`ab92891`, ready for merge)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Status Summary
- **Waves `I-1..I-13` COMPLETE!** (`287/287` in `pytests/inference/` [0 skips], `ruff` & `mypy` 0 errors across 34 files, `STAGED_HYGIENE_OK`; merged cleanly onto `main@d04446e` with 100% compatibility against Group U `O-01`/`O-03` & Group O `O-04` Part 1; Group I `RD-008` canon merged & `APPROVED`; `o02_t09_live.py` runner merged `547f190`).

## Active & Upcoming Triggers (`RD-008` Observability Batch)
1. **Wave `I-12b` — Clean Live Run 2 Capture (`O-02-T09` Persisted Report, ~23:00 MSK):** Trigger: Root confirms replacement L40 VM & Phoenix tunnel (`127.0.0.1:11434` + `127.0.0.1:6006`) are online. Action: launch a fresh coder to run `LANGSMITH_TRACING=false uv run --no-sync python -m stackhand.inference.o02_t09_live` (~90s), persist sanitized `models/inference/stand_reports/o02_t09_live_ttft_report.{json,md}` + `<!-- O02_T09_LIVE_TTFT_SECTION -->` in `README.md`, and add the persisted-artifact assertion test in `pytests/inference/test_o02_t09_live.py`!
2. **Phoenix Lookup Consolidation (`01c` / `01.7`):** Group O's `stackhand/observability/phoenix.py` (`fetch_phoenix_trace_spans` / `verify_span_tree`) is merged on `main`; `i11_runner.py` / `o02_t09_live.py` can optionally delegate to it when directed.
3. **Group O `O-06` Leader `3/2/1` Eval & `I12` Audit:** Group E & O can now directly call `extract_manifest_repeat_schedule(..., strict=True)`, `validate_strict_manifest_schedule_and_params`, `build_gpu_observations_from_model_events`, and `summarize_cycle_gpu_costs`; Group I is ready to run full `O-06` `I12` reconciliation once the leader `3/2/1` cycle finishes.

## Closed Watchpoints
- [x] `I-1..I-12a` — ALL CLOSED & MERGED (`main@547f190`).
- [x] `I-13` (`O-06` `06.2` strict schedule/param validation & `06.7` start-anchored GPU cost accounting + 27 offline tests in `test_o06_schedule_strict.py`, merged atop `main@d04446e`) — **CLOSED (`39cf968`, ready for merge)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

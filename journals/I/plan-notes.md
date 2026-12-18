# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Status Summary
- **Waves `I-1..I-11` COMPLETE!** (`251/251` in `pytests/inference/`, `1,180 passed` full repo, `ruff` & `mypy` 0 errors across 31 files; Group I canon `docs/canon/{design/ollama-baseline.md,contracts/inference-client.md}` updated for `RD-008` and **`VERDICT: APPROVED`** by independent read-only Canon Reviewer; `group-I-code@9fea9d8` synced 100% with `OD-002` & Senior U; `0` real public stand/GPU/VPS IPs / SSH keys / `/Users/` paths).

## Active & Upcoming Triggers (`RD-008` Observability Batch)
1. **Live 4-Role `O-02-T09` TTFT Verification on Patched L40 Ollama (`127.0.0.1:11434`):** Root confirmed patched stand Ollama `v0.40.21` (`e0e73013` / `llama.cpp b12973`) with `02e` `CLOCK_MONOTONIC` TTFT headers is LIVE on L40. Immediately upon Root merge of `I-11` + L40 slot confirmation, launch a fresh coder to run live 4-role `O-02-T09` (`build_i10_four_role_reference_inputs` on `stackhand-qwen38-27b:q8`, verifying real TTFT pair + negative fault-injection cases + control parity on POST bytes / thinking / argument types / attempt counts + persisted sanitized protocol).
2. **Phoenix Lookup Consolidation (`01c` / `01.7`):** Once Group O merges `stackhand/observability/phoenix.py` (`fetch_phoenix_trace_spans` / `verify_span_tree`) into `main`, `i11_runner.py` can optionally delegate to the unified Phoenix verifier (trigger: `O-01` merge to `main`).
3. **Group O `O-06` Leader `3/2/1` Eval & `I12` Audit:** Ready to run `stackhand.inference.baseline` reconciliation & hardware GPU audit on the `O-06` leader `stackhand-qwen38-27b:q8` `3/2/1` cycle once completed.

## Closed Watchpoints
- [x] `I-1..I-10` — ALL CLOSED & MERGED (`main@d22438f`).
- [x] `I-11` (`RD-008` Observability Batch `O-01` `01.4`, `O-02` `02.3`–`02.7`/`T04`–`T09`/`T11`, `O-04` item 5/`04.4`, plus `RD-008` canon sync `ollama-baseline.md` & `inference-client.md` **`VERDICT: APPROVED`**) — **CLOSED (`9fea9d8`, ready for merge)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

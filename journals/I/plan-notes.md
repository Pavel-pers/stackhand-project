# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Dependencies
1. **I-1 (`I-1-native.md`, CP1):** No sibling code blockers. Must export clean, stable contract types (`ModelInput`, `Reply`, `Failure`, `NotSent`, attempt adapter, request preparation preserving exact bytes) so A02/A03 can import them right after I-1 merges into `main`. Notify Senior A immediately after merge.
2. **I-2 (`I-2-context.md`, CP1):** Depends on I-1 + GGUF tokenizer metadata (vocab, BPE, special tokens) for both `Qwen3.8-27B-Q8_0` and `Qwen3.6-35B-A3B-Q8_0` + Ollama `0.40.21` renderer logic. Exports Modelfiles in `models/inference/` + SHA256SUMS + full-input context budget checker (`57344`/`57345` at `65536 - 8192`) + raw text token counter for H02. **Watchpoint:** Check with Root when L40 GGUF downloads finish or whether tokenizer metadata / `tokenizer.json` / GGUF headers are locally accessible or extractable from `/mnt/storage/gguf/` via L40. Notify Senior H once raw text token counter is merged.
3. **I-3 (`I-3-turn.md`, CP1):** Depends on I-1 + I-2. Implements `run_turn`, single active slot, 120s total deadline after slot acquisition, A06 admission hook, single `network`-only byte-identical retry, Stop/cancellation propagation, U02 event emission (`model.preflight`, `model.started`, `model.finished`), and build identity metadata for manifest. Coordinate A06 admission interface with Senior A and U02 event payload fields with Senior U before/during I-3.
4. **I-4 (`I-4-scripted.md`, CP1):** Depends on I-3. Implements finite-queue scripted source (`I06`) on the same `attempt`/`run_turn` boundary, snapshot recording, leftover/exhaustion failure enforcement, `is_fixture=true` provenance, plus cross-group integration tests as A, H, U, E merge. Immediately provide executable example to Seniors A and E upon local green pass.
5. **I-5 (`I-5-stand.md`, CP2):** Depends on I-2..I-4 + live L40 Ollama `0.40.21` with both pinned GGUFs (`Qwen3.8-27B-Q8_0` and `Qwen3.6-35B-A3B-Q8_0`). Verify named `think="low"` via `/api/show`, native tool->result->tool, thinking preservation after user clarification, `_debug_render_only` + `prompt_eval_count` calibration on short and `57344` inputs, and long context (first agent call, 20-handle accumulation, long add-server) with real A/H inputs.
6. **I-6 (`I-6-baseline.md`, CP4):** Depends on I-5 + E15–E17 comparable runs on L40 (`$0.50/h`). Produce latency/VRAM/GPU-time/cost comparison and co-author ADR 008 with Senior E.

## Deferred Checks & Triggers
- [ ] **Trigger: I-1 merge to `main`** → Notify Senior A of exported types & exact module paths in `stackhand.inference` (`ModelInput`, `Reply`, `Failure`, `NotSent`, `AIMessage` conventions for `ollama_tool_calls`, `reasoning_content`, local ID origin).
- [ ] **Trigger: I-2 start** → Verify availability of GGUF headers / tokenizer metadata for both pinned candidates (`Qwen3.8-27B` rev `04022f6` and `Qwen3.6-35B-A3B` rev `eb0b3cc`); escalate to Root if L40 download/extraction is needed.
- [ ] **Trigger: I-3 start** → Check `main` for A06 admission protocol and U02 journal event schema (message Seniors A & U if needed) so `run_turn` hooks align seamlessly.
- [ ] **Trigger: I-5 stand check** → Close I-1 deferred live-engine checks: actual Ollama `0.40.21` support for `think="low"` on both models and preservation of previous `reasoning_content` after user clarification and `[Граф]` marker.
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run I-1 raw-vs-SDK 4-loss-mode diagnostic tests to verify which HTTP-boundary overrides remain necessary.

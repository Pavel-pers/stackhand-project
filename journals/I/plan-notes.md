# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Dependencies
1. **I-1 (`I-1-native.md`, CP1) — DONE (pending merge):** Code on `group-I-code` (`82a1e6f`), docs on `group-I-docs`. As soon as Root merges `group-I-code` into `main`, notify Senior A with exact `stackhand.inference` symbols (`ModelInput`, `Reply`, `Failure`, `NotSent`, `RAW_TOOL_CALLS_KEY`, `REASONING_CONTENT_KEY`, `LOCAL_TOOL_CALL_IDS_KEY`, `extract_engine_metrics`).
2. **I-2 (`I-2-context.md`, CP1) — NEXT:** Depends on I-1 + GGUF tokenizer metadata (vocab, merges/BPE, special tokens, chat template) for both `Qwen3.8-27B-Q8_0` (`04022f6`) and `Qwen3.6-35B-A3B-Q8_0` (`eb0b3cc`) + Ollama `0.40.21` renderer rules. L40 already has both verified GGUFs in `/mnt/storage/gguf/` and Ollama `0.40.21` tunneled on `127.0.0.1:11434` (`add4000`).
   - **Action when starting I-2:** Ask Root / verify how GGUF header metadata (small JSON/tokenizer metadata extracted from the GGUF headers, NOT full 30 GB weights!) should be stored/accessed in `models/inference/` or local cache so CPU-only `pytest` in `pytests/inference/` runs fast, deterministically, and hash-verified for both candidates without requiring live GPU/network.
   - Notify Senior H as soon as I-2 merges so H02 can wire the exact raw-text token counter function (`str -> int`).
3. **I-3 (`I-3-turn.md`, CP1):** Depends on I-1 + I-2. Implements `run_turn`, A06 admission hook, 120s total deadline after slot acquisition, single `network`-only byte-identical retry, Stop/cancellation propagation, U02 events (`model.preflight`, `model.started`, `model.finished`), and build identity metadata. Coordinate A06 admission & U02 event payloads with Seniors A & U when starting I-3.
4. **I-4 (`I-4-scripted.md`, CP1):** Depends on I-3. Finite-queue scripted source (`I06`) on the same `AttemptClient` boundary, snapshot recording, leftover/exhaustion failure enforcement, `is_fixture=true` provenance, and cross-group integration tests as A/H/U/E merge. Deliver executable example to Seniors A & E immediately on local pass.
5. **I-5 (`I-5-stand.md`, CP2):** Depends on I-2..I-4 + L40 Ollama `0.40.21` (already ready!). Verify Modelfile creation (`ollama create`), `/api/show` `thinking.values` (`low`), native tool→result→tool, thinking preservation after user clarification and `[Граф]` marker, `_debug_render_only` + `prompt_eval_count` calibration on short and `57344` inputs, local `57345` refusal (0 POSTs), and long context measurements with real A/H inputs.
6. **I-6 (`I-6-baseline.md`, CP4):** Depends on I-5 + E15–E17 comparable runs on L40 (`$0.50/h`). Latency/VRAM/GPU-time/cost table + joint ADR 008 with Senior E.

## Deferred Checks & Triggers
- [ ] **Trigger: I-1 merged to `main`** → Notify Senior A of exact merged exports in `stackhand.inference`.
- [ ] **Trigger: I-2 start** → Request/confirm GGUF header tokenizer metadata extraction from L40 `/mnt/storage/gguf/*.gguf` (or existing artifacts in `docs/sources/`) for both pinned candidates so I-2 CPU tests verify exact GGUF token IDs with SHA-256 tamper checks.
- [ ] **Trigger: I-2 merged to `main`** → Notify Senior H of exported raw-text token counter (`str -> int`) for H02 summary truncation.
- [ ] **Trigger: I-3 start** → Check `main` for merged A06 admission interface and U02 journal event schema (message Seniors A & U to confirm exact field names).
- [ ] **Trigger: I-5 stand check** → Close I-1 deferred live-engine checks: actual Ollama `0.40.21` support for `think="low"` on both models and preservation of previous `reasoning_content` after user clarification & `[Граф]` marker.
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes` to audit which boundary overrides remain necessary.

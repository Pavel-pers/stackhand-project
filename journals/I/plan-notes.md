# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Dependencies
1. **I-1 (`I-1-native.md`, CP1) — MERGED (`2493df8`):** Adopted live by Group A `A-01`.
2. **I-2 (`I-2-context.md`, CP1) — DONE (pending merge):** Code on `group-I-code` (`4394072`), docs on `group-I-docs`. As soon as Root merges `group-I-code` into `main`, notify Senior H (`load_text_token_counter(profile) -> Callable[[str], int]`) and Senior E (Modelfile/profile manifest identity helpers).
3. **I-3 (`I-3-turn.md`, CP1) — NEXT:** Depends on I-1 + I-2. Implements `run_turn`:
   - Single-source `ContextBudgetGate` check prior to admission (`57344`/`57345` + step-tagged `InferencePreflightError` propagation with `input_tokens=None`).
   - Atomic A06 admission protocol before EVERY physical send (100 work / 400 add cap), single active slot (`batch=1`), 120s overall deadline AFTER slot acquisition, single `network`-only byte-identical retry (NEVER retry `timeout`/`http`/`protocol`), Stop/cancellation propagation (0 budget spent if cancelled before POST, 1 accounted cancelled attempt if cancelled mid-POST, slot always released).
   - Direct U02 journal observation protocol + adapter for merged `stackhand.app.journal.JournalStore` (`record_model_preflight`, `record_model_started`, `record_model_finished`, timezone-aware UTC timestamps, nullable engine usage, `format_valid` left to A03/U02).
   - Run build identity helper (`BuildIdentity` / `manifest_identity()`) distinguishing two digests under one tag and identical prompt hashes across distinct histories.
4. **I-4 (`I-4-scripted.md`, CP1):** Depends on I-3. Finite-queue scripted source (`I06`) on the same `AttemptClient`/`run_turn` seam, immutable input snapshots, leftover/exhaustion test failure enforcement, `is_fixture=true` + leaf/fixture provenance, and live cross-group integration verification with A, H, U, E. Deliver executable example to Seniors A & E immediately on local pass.
5. **I-5 (`I-5-stand.md`, CP2):** Depends on I-2..I-4 + L40 Ollama `0.40.21` (already ready!). Create both tags via `ollama create`, capture `runtime_tag_digest`, check `/api/show` `thinking.values` (`low` vs boolean-only on MoE!), verify tool→result→tool and thinking preservation after user clarification (note: `qwen3.5` renderer drops pre-clarification thinking in Ollama `0.40.21` source — test empirically on live L40 tag and record finding per `ollama-baseline.md`!), calibrate `build_calibration_cases` (`short`, `57344`, `57345`) against `_debug_render_only` and `prompt_eval_count`, and measure long context with real A/H inputs.
6. **I-6 (`I-6-baseline.md`, CP4):** Depends on I-5 + E15–E17 comparable runs on L40 (`$0.50/h`). Latency/VRAM/GPU-time/cost table + joint ADR 008 with Senior E.

## Deferred Checks & Triggers
- [x] **Trigger: I-1 merged to `main`** → Notified Senior A (`2493df8`); `A-01` already integrated.
- [x] **Trigger: I-2 start** → Root provided verified GGUF header metadata & Ollama `v0.40.21` Go renderer sources on `main` (`2493df8`); verified 100% token-ID parity locally.
- [ ] **Trigger: I-2 merged to `main`** → Notify Senior H of `load_text_token_counter(profile) -> Callable[[str], int]` (already verified against `Observation.bounded`) and Senior E of `BuildProfile.manifest_identity()`.
- [ ] **Trigger: I-3 start** → Inspect merged `stackhand.app.journal.JournalStore` (already on `main`) and check whether Group A's `A-02`/`A-03` has merged an A06 admission interface yet; align `run_turn` admission protocol with A06 and event emission with `JournalStore`.
- [ ] **Trigger: I-5 stand check** → Close I-1 & I-2 live-engine checks on L40 Ollama `0.40.21`: `ollama create` for both Modelfiles, live `runtime_tag_digest`, `/api/show` `thinking.values` (`think="low"` on `Qwen3.8-27B` vs `Qwen3.6-35B-A3B`), thinking preservation after user clarification and `[Граф]` marker, `_debug_render_only` & `prompt_eval_count` calibration on `short` and `57344`, and 0 POSTs on `57345`.
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Dependencies
1. **I-1 (`I-1-native.md`, CP1) — MERGED (`2493df8`):** Adopted live by Group A `A-01`.
2. **I-2 (`I-2-context.md`, CP1) — MERGED (`867f027`):** Shared with Seniors H & E; L40 `ollama create` for both Modelfiles launched in background by Root.
3. **I-3 (`I-3-turn.md`, CP1) — DONE (pending merge):** Code on `group-I-code` (`ea946b1`), docs on `group-I-docs`. Upon merge into `main`, notify:
   - **Senior A:** `TurnRunner` / `run_turn`, `AttemptAdmission` / `AdmissionPermit` / `SessionCallBudget`, `TurnContext` (accepts `"local_agent"` natively!), and `hash_prompt_instruction` ready for `A-03`/A06.
   - **Senior U:** `JournalStoreTurnObserver` verified live against `JournalStore` + `ev` view + `SLI_SQL_QUERY` (note `"local_agent" -> "local"` normalization).
   - **Senior E:** `RunBuildIdentity` (`.manifest_dict()`, `.build_hash`, `.same_series_configuration()`) ready for `E16`.
4. **I-4 (`I-4-scripted.md`, CP1) — NEXT:** Depends on I-3. Implements finite-queue scripted source (`I06`) on the EXACT `AttemptClient` / `TurnRunner.run_turn` seam:
   - Immutable deep-copied snapshots of `(messages, tools, prepared.body)` per attempt (immune to post-hoc history mutation!).
   - Each started imitation spends 1 admission permit and consumes 1 element (`Reply` or `Failure`); pre-send refusal (`context_overflow` / `model_call_limit`) preserves remaining queue untouched.
   - Exhausted-queue extra attempt AND leftover elements at scenario end fail the test cleanly (even if graph caught an error!); missing mandatory fixture before start marks check incomplete (0 attempts).
   - `is_fixture=True`, leaf version, and `fixture_ref` on EVERY scripted observation (including scripted failures), real build fields absent; real-model + stubbed-handle marks fixture only on handle result.
   - Provide executable integration example for A & E (covering 10 quota-exceeded calls, questions, cards, network retry, ceilings 100/400).
   - Cross-group integration checks against ALL real sibling components already merged on `main` (`A-01` + `A-02`/`A-03` if merged, `H-P1`/`H-P2`, `U-P1`/`U-P2` including SSE disconnect + thinking isolation!, and `E` case format/runner if merged). Explicitly record any still-unmerged sibling check as deferred with its revisit trigger!
5. **I-5 (`I-5-stand.md`, CP2):** Live L40 Ollama `0.40.21` stand verification on `stackhand-qwen38-27b:q8` and `stackhand-qwen36-35b-a3b:q8` (already being created on L40!). Capture live `runtime_tag_digest`, `/api/show` `thinking.values`, native Russian tool→result→tool, thinking retention after user clarification & `[Граф]` marker, `_debug_render_only` & `prompt_eval_count` calibration on `short`/`57344`/`57345`, and long context (first agent call, 20-handle accumulation, long add-server) with real A/H inputs.
6. **I-6 (`I-6-baseline.md`, CP4):** Comparable baseline runs on L40 (`$0.50/h`) with Group E + joint ADR 008.

## Deferred Checks & Triggers
- [x] **Trigger: I-1 merged** → Notified Senior A (`2493df8`); `A-01` integrated.
- [x] **Trigger: I-2 merged** → Notified Seniors H & E (`867f027`).
- [x] **Trigger: I-3 start** → Integrated directly against real `stackhand.app.journal.JournalStore` + `ev` view + `SLI_SQL_QUERY` and Group A `assemble_orchestrator_input`.
- [ ] **Trigger: I-3 merged to `main`** → Notify Seniors A, U, and E of `TurnRunner`/`run_turn`, `AttemptAdmission`/`SessionCallBudget`, `JournalStoreTurnObserver`, and `RunBuildIdentity`.
- [ ] **Trigger: I-4 start / merge** → Immediately deliver executable I06 scripted queue example to Seniors A & E; run real-component cross-group checks against every merged sibling (`A`, `H`, `U`, `E`) and list any still-unmerged check (e.g., `A06` live graph or `E05` runner) with revisit trigger.
- [ ] **Trigger: I-5 stand check** → Close I-1 & I-2 live-engine checks on L40 Ollama `0.40.21`: live `runtime_tag_digest`, `/api/show` `thinking.values` (`low` vs boolean-only on MoE), thinking retention after user clarification & `[Граф]` marker, `_debug_render_only` & `prompt_eval_count` calibration on `short`/`57344`, 0 POSTs on `57345`, VRAM/latency measurements.
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

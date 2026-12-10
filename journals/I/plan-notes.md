# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Dependencies
1. **I-1..I-3 (CP1) — MERGED (`2493df8`, `867f027`, `e710eb4`).**
2. **I-4 (`I-4-scripted.md`, CP1) — DONE (pending merge, `faaad11`):** Completes ALL Group I CP1 deliverables! Upon Root merge into `main`, immediately notify **Senior A** and **Senior E** with exact `ScriptedAttemptClient` (`I06`) exports and `python -m stackhand.inference.scripted_examples`.
3. **I-5 (`I-5-stand.md`, CP2) — NEXT:** Live L40 Ollama `v0.40.21` stand verification (`http://127.0.0.1:11434` via persistent SSH tunnel; BOTH tags `stackhand-qwen38-27b:q8` digest `fc2c2411...` and `stackhand-qwen36-35b-a3b:q8` digest `1f00a0f1...` ALREADY built on L40!).
   - **I09 (both tags sequentially, `batch=1`):**
     - Verify GGUF commit/size/SHA-256, Modelfile SHA-256, Ollama `0.40.21`, tag name & live `runtime_tag_digest` from `/api/tags`, `/api/show` template/renderer/capabilities/`thinking.values`.
     - Verify `think="low"` in JSON against `/api/show` `thinking.values` and actual `_debug_render_only=true` `_debug_info.rendered_template`! Explicitly document compatibility verdict for `stackhand-qwen38-27b:q8` (`qwen3.8` renderer) vs `stackhand-qwen36-35b-a3b:q8` (`qwen3.5` boolean-only renderer & thinking retention after `[Граф]` / user clarification!).
     - Run Russian native local-agent chain (`host.now_resources` -> `ToolMessage` -> `answer`), preserving ID, `tool_name`, and exact value.
     - Verify orchestrator thinking-marker retention across: (1) first rejection, (2) rejection after executed pair, (3) two consecutive rejections (`T1`/`T2`, `D1`->`D2`), and (4) user clarification (`prompt`) via `ModelInput` -> HTTP JSON -> `_debug_info.rendered_template`!
     - Calibrate `short` and `57344` control inputs (`build_calibration_cases`): compare local render vs `_debug_info.rendered_template` AND local `input_tokens` vs real generation `prompt_eval_count` (without `_debug_render_only`) with `truncate=false`. Verify `57345` via `run_turn` produces 0 permits, 0 POSTs, `NotSent("context_overflow", 57345, 0)`, `model.preflight(sent=False)`.
     - Capture live VRAM (`nvidia-smi` or Ollama `/api/ps` `size_vram`) and actual loaded `num_ctx=65536`.
   - **I10 (long context on compatible build(s)):**
     - Check catalog parity (server with `web` includes `web.cert_expiry`, without `web` excludes it; both include `host.ssh_access`, `host.log_errors`, `answer`, `escalate`).
     - Measure local agent first turn + accumulation up to 20 handle summaries + thinking on full Program-Minimum catalog (`stackhand.handles.available`), checking validity, handle choice, args, fact/timestamp fidelity (or clean pre-send overflow stop) vs §3.2 6–20k / 45–60k orientation points! (Check if Group A `A-03`+ real Russian prompts `A14`/`A18` are merged by I-5 start; if not yet merged, use canon prompts from `docs/canon/prompts/{local-agent,inspector,curator,orchestrator}.md` with real `stackhand.agents` projections & note exact prompt hash + re-check trigger!)
     - Measure long add-server flow (inspection -> clarification -> `submit` -> curator card revision), confirming curator sees only artifact + own dialog (zero inspector history, zero SSH key).
   - **Important for local pytest hygiene:** Separate live-stand tests (marked e.g. `@pytest.mark.stand` or skipped when `STACKHAND_RUN_LIVE_OLLAMA=1` is not set? WAIT: remember zero skips in standard `pytest`! Put live L40 verification runner in `stackhand/inference/stand_check.py` (CLI generating structured protocol artifacts in `runs/i5-stand/` or `models/inference/`), plus deterministic unit tests in `pytests/inference/test_stand_check.py` using `httpx.MockTransport`, AND run the live L40 CLI during I-5 to collect real empirical protocols & evidence — that way `pytest` stays 100% deterministic, fast, zero-skip, and CPU-safe while I-5 produces 100% authentic live L40 stand evidence!).
4. **I-6 (`I-6-baseline.md`, CP4):** Depends on I-5 + U13 (`U-P3`) + E15–E17 comparable baseline runs on L40 (`$0.50/h`). Latency/GPU-time/cost analyzer + comparable series verification + joint ADR 008 with Senior E.

## Deferred Checks & Triggers
- [x] **Trigger: I-1 merged** → Notified Senior A (`2493df8`).
- [x] **Trigger: I-2 merged** → Notified Seniors H & E (`867f027`).
- [x] **Trigger: I-3 merged** → Notified Seniors A, U, & E (`e710eb4`).
- [ ] **Trigger: I-4 merged to `main`** → Immediately notify Seniors A and E of `ScriptedAttemptClient` (`I06`), `ScriptedProvenance`, `check_eval_variant_ready`, and `python -m stackhand.inference.scripted_examples`.
- [ ] **Trigger: Group A merges `A-03` (live LangGraph A06 session loop)** → Re-verify `I-4` Rows 6, 7, 10, 11 against real compiled LangGraph A06 session-closing transitions (`model_limit`, `stopped`, `internal_error`).
- [ ] **Trigger: Group E merges `E-F03` (E05 CLI runner)** → Re-verify `I-4` Row 12 (`system` mode `[network, answer-user]` + missing fixture -> `incomplete`) through the real E05 CLI (also explicitly listed in `I-6` Acceptance Row «Интеграция E05»).
- [ ] **Trigger: Phase I-5 start (L40 live Ollama `0.40.21`)** → Close all I-1 & I-2 live-engine checks (`runtime_tag_digest`, `/api/show` `thinking.values`, `think="low"`, thinking retention after `[Граф]` & user clarification, `_debug_render_only` & `prompt_eval_count` calibration on `short`/`57344`, 0 POSTs on `57345`, VRAM, I10 long context).
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

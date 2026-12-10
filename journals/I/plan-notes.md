# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **Phases `I-1`, `I-2`, `I-3`, `I-4`, `I-5`:** ALL MERGED ON `main` (`a82e588`)!
- **Phase `I-6` Part 1 (Deterministic `I11`/`I12` + `E05` integration):** COMPLETE (`49f44e1`, `586/586` repo tests green, awaiting Root merge!).

## Remaining Live CP2/CP4 Work & Explicit Triggers
1. **Trigger: Group H merges `H-P4` (recursive `#/$defs/...` `$ref` inlining in `Handle.tool_schema()`):**
   - Run targeted live L40 re-check of `I10` `first_turn` (`host.load_peaks` & `host.log_errors`) on `stackhand-qwen38-27b:q8` to confirm Ollama `0.40.21` `PARSER qwen3.5` parses `window` natively as JSON `dict` (`format_valid=True`), and refresh `models/inference/stand_reports/qwen38-27b.json` + `README.md`!
2. **Trigger: CP4 Ready (after `H-P4..H-P7`, `A-05..A-07`, `U-P6..U-P7`, and `E15`/`E16`/`E17` stand runs on L40):**
   - **Controlled `RD-006` experimental tag gate (`stackhand-qwen36-35b-a3b:q8-r38` with `RENDERER qwen3.8`):** If Root activates the single-variable `RENDERER qwen3.8` config cycle on L40, run `I-5` stand gate (`think="low"` + 5/5 orchestrator thinking retention + Russian tool-calling + calibration) first; ONLY include in apples-to-apples E17 comparison if it passes, otherwise keep `qwen36-35b-a3b:q8` as clearly flagged non-canonical diagnostic series (`think=True`).
   - **Phase `I-6` Part 2 (`I11` + `I12` live runs & joint ADR 008):**
     - Run live `I11` minimal (4-call) & typical (5–7 call) path latency & uniform measured-GPU-cost (`$0.50/h` RD-003) calculations via `python -m stackhand.inference.baseline` over live E09/E12/U13 & E17 `runs/<id>/`.
     - Produce final §8.1 table & ADR 008 decision report via `evaluate_adr008_decision` + `render_adr008_markdown`.
     - Draft joint ADR 008 entry in `docs/canon/decisions.md` on a dedicated canon branch (`canon-I-adr008`), run independent `canon-reviewer` (`Model: "inherit"`), obtain explicit sign-off from **Senior E** (and verify zero impact on A/H/U), and submit to **Root Agent** for final merge!

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & peer handoffs (A, H, U, E) — CLOSED.
- [x] `I-4` Row 6/7/10/11 live A06 graph check — CLOSED in `A-03` (`c4a45cb`).
- [x] `I-1`/`I-2` live L40 Ollama `0.40.21` calibration & thinking retention — CLOSED in `I-5` (`a82e588`).
- [x] `I-4` Row 12 / `I-6` Row 5 real `E05` CLI & `run_system_i06_scenario` integration — CLOSED in `I-6` Part 1 (`49f44e1`).
- [ ] **Trigger: `I-6` Part 1 merged to `main`** → Notify **Senior E** & **Senior U** of `stackhand.inference.baseline` CLI & public API (`compare_eval_cycles`, `evaluate_adr008_decision`, `compute_baseline_latency`, `compute_gpu_cost`) ready for CP4 `E17` / ADR 008!
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

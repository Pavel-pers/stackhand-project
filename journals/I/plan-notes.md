# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **Phases `I-1..I-5`, Post-`H-P4` Live I10 100% PASS (`84c47cf`, pending merge), and `I-6` Part 1 (`49f44e1`):** ALL COMPLETE!

## Remaining Live CP4 Trigger (Only One Left for Group I!)
- **Trigger #2 — CP4 Ready (after `H-P5..H-P7`, `A-07`, `U-P6..U-P7`, and `E15`/`E16`/`E17` stand runs on L40):**
  1. **Controlled `RD-006` experimental tag gate (`stackhand-qwen36-35b-a3b:q8-r38` with `RENDERER qwen3.8`):** If Root authorizes creating/testing `stackhand-qwen36-35b-a3b:q8-r38` on L40, run `I-5` stand gate (`think="low"` + 5/5 orchestrator thinking retention + Russian native tool-calling + calibration) first; ONLY include in apples-to-apples E17 comparison if it passes, otherwise keep `qwen36-35b-a3b:q8` as clearly flagged non-canonical diagnostic series (`think=True`).
  2. **Phase `I-6` Part 2 (`I11` + `I12` live runs & joint ADR 008):**
     - Run live `I11` minimal (4-call) & typical (5–7 call) path latency & uniform measured-GPU-cost (`$0.50/h` RD-003) calculations via `python -m stackhand.inference.baseline` over live E09/E12/U13 & E17 `runs/<id>/`.
     - Produce final §8.1 table & ADR 008 decision report via `evaluate_adr008_decision` + `render_adr008_markdown`.
     - Draft joint ADR 008 entry in `docs/canon/decisions.md` on a dedicated canon branch (`canon-I-adr008`), run independent `canon-reviewer` (`Model: "inherit"`), obtain explicit sign-off from **Senior E** (and verify zero impact on A/H/U), and submit to **Root Agent** for final merge!

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & peer handoffs (A, H, U, E) — CLOSED.
- [x] `I-4` live A06 graph check — CLOSED in `A-03` (`c4a45cb`).
- [x] `I-1`/`I-2` live L40 Ollama `0.40.21` calibration & thinking retention — CLOSED in `I-5` (`a82e588`).
- [x] `I-4` Row 12 / `I-6` Row 5 real `E05` CLI & `run_system_i06_scenario` integration — CLOSED in `I-6` Part 1 (`49f44e1`).
- [x] Post-`H-P4` live L40 `$ref`-inlining verification (`host.load_peaks` & `host.log_errors` -> real JSON `dict`, I10 100% PASS, 13/13 Phoenix traces) — **CLOSED (`84c47cf`)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

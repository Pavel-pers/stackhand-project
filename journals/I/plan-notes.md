# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **ALL 6 Group I Phases (`I-1..I-6` / `I01..I12`) COMPLETE!**
  - `I-1..I-5`, Post-`H-P4`, `I-5b / RD-006`, `I-6 Part 1`, `I-6 Part 2a` (`I11`) — ALL MERGED ON `main`.
  - `I-6 Part 2b` (`I12` + Draft Joint ADR 008, `0cb11f6`) — COMPLETE (`440/440` cross-audit checks, `0` discrepancies, `900` full-repo pytest passed, `208/208` `pytests/inference`, `ruff`/`mypy` clean), awaiting Root merge!

## Upcoming Coordination Triggers (Post-CP4-Baseline Window Until 20:00 MSK)
1. **Canon ADR 008 Integration (`docs/canon/decisions.md`):** Upon Root & Senior E sign-off on `models/inference/stand_reports/adr008_baseline_analysis.md` + `runs/e18-release/adr008-evidence.md`, open dedicated canon branch `canon-I-adr008`, add the concise audited ADR 008 entry (signed `группа I` + co-signed `группа E`), run independent `canon-reviewer` (`Model: "inherit"`), obtain Senior E agreement, and submit to Root for final merge into `main`.
2. **Post-Tune Single-Variable Wave (Prompt / Handle-Description Tuning by Group A & Group H):**
   - `stackhand/inference/stand_check.py` and `pytests/inference/test_scripted_and_interfaces.py` are ALREADY backwards-compatible with Group A's upcoming `REJECTED_ACTION_MARKER` recency diagnostic suffix (`0cb11f6`).
   - Ready to re-run `python -m stackhand.inference.baseline adr008` / `compare` (and `I11` if requested) to measure exact before/after delta on both candidates after the tuning wave!
   - If Root later triggers a §8.2 constrained-decoding experiment, keep it strictly isolated in its own single-variable config cycle.

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & cross-group handoffs (A, H, U, E) — CLOSED.
- [x] `I-5` + Post-`H-P4` + `I-5b / RD-006` live L40 verification (`qwen38-27b` & `qwen36-35b-a3b-r38`) — CLOSED.
- [x] `I-6 Part 1` deterministic analyzer & `E05` CLI check — CLOSED.
- [x] `I-6 Part 2a` uniform hardware `HardwareGpuSampler` + live `I11` two-path baseline — CLOSED (`61d4526`).
- [x] `I-6 Part 2b` independent `E17 + I11` reconciliation (`440/440` checks, `0` discrepancies, `1,060/1,060` 0-drift tokens) & draft joint ADR 008 (`adr008_baseline_analysis.{json,md}`) + Group A `REJECTED_ACTION_MARKER` compatibility — **CLOSED (`0cb11f6`)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

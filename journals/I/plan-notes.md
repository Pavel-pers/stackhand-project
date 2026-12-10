# Group I (Inference & Ollama Baseline) — Plan Notes & Watchpoints

## Peer Senior Coordinates
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior U (Interface): `848e266a-f518-46d9-a396-1b56b8155b2b`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Status Summary
- **ALL 6 Core Group I Phases (`I-1..I-6` / `I01..I12`) + Audit Refactor & Hygiene (`I-7`, `0b87201`) COMPLETE!** (`950 passed`, `217/217` in `pytests/inference/`, `ruff` & `mypy` 0 errors, 0 real stand public IPs across code/reports/tests).

## Upcoming Coordination Triggers (Post-CP4-Baseline Window Until 20:00 MSK)
1. **Canon ADR 008 Integration (`docs/canon/decisions.md`):** Upon Root & Senior E sign-off on `models/inference/stand_reports/adr008_baseline_analysis.md` + `runs/e18-release/adr008-evidence.md` (and any post-tune delta update), open dedicated canon branch `canon-I-adr008`, add the concise audited ADR 008 entry (signed `группа I` + co-signed `группа E`), run independent `canon-reviewer` (`Model: "inherit"`), obtain Senior E agreement, and submit to Root for final merge into `main`.
2. **Post-Tune Single-Variable Wave (Prompt / Handle-Description Tuning by Group A & Group H):**
   - Ready to re-run `python -m stackhand.inference.baseline adr008` / `compare` (and `I11` if requested) to measure exact before/after delta on both candidates after the tuning wave!

## Closed Watchpoints
- [x] `I-1..I-4` CP1 deliverables & cross-group handoffs (A, H, U, E) — CLOSED.
- [x] `I-5` + Post-`H-P4` + `I-5b / RD-006` live L40 verification (`qwen38-27b` & `qwen36-35b-a3b-r38`) — CLOSED.
- [x] `I-6` Parts 1, 2a (`I11`), 2b (`I12` `440/440` cross-audit & draft joint ADR 008) — CLOSED.
- [x] `I-7` audit refactoring (`_artifacts.py` upsert/sanitizer/ps parser, 0 real public stand IPs across code/reports/tests, targeted dedup & typing polish) — **CLOSED (`0b87201`)!**
- [ ] **Trigger: Any SDK upgrade (`langchain-ollama`, `langchain-core`, `ollama`, `httpx`)** → Re-run `test_pinned_sdk_baseline_reproduces_four_loss_modes`.

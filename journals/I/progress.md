# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Milestone:** Post-`H-P4` live L40 I10 `$ref`-inlining verification (`stackhand-qwen38-27b:q8`) — **100% PASS, READY FOR MERGE TO `main`** (awaiting Root merge + CP4 Trigger #2 for live `I-6` Part 2 / `RD-006` `q8-r38` gate / ADR 008!)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `4d5ef7c` (includes `H-P4`, `A-06`, `U-P5`, `E-F04`, `I-1..I-6 Part 1`)
- **Active coder:** None (Post-`H-P4` Re-Check coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `84c47cf`
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1 | I01–I03 | Merged (`2493df8`) | `82a1e6f` | `0391718` | All 7 invariants & 9 acceptance rows (`45 passed`). Live L40 checks closed in I-5. | SDK 4-loss re-check → any SDK bump. |
| I-2 | I04–I05 (local) | Merged (`867f027`) | `4394072` | `0dbeda7` | Both Modelfiles, `SHA256SUMS`, Ollama `0.40.21` renderers, verified GGUF tokenizer, `57344`/`57345` gates, H02 counter (`231 passed`). Live calibration closed in I-5 (`0-char`, `0-token`). | None. |
| I-3 | I05, I07–I08 | Merged (`e710eb4`) | `ea946b1` | `da8c7f9` | `TurnRunner`/`run_turn`, two-phase A06 admission, single `network` retry, Stop, `RunBuildIdentity`, `JournalStoreTurnObserver` (`307 passed`). Live A06 closed in `A-03`. | None. |
| I-4 | I06 + interfaces | Merged (`de44c12`) | `faaad11` | `ea0587b` | `ScriptedAttemptClient`, `ScriptedProvenance`, `scripted_examples`, all 6 invariants & 12 rows (`402 passed`). A06 closed in `A-03`; `E05` closed in `I-6` Part 1. | None! |
| I-5 + Post-`H-P4` Re-Check | I04–I05 (stand), I09–I10 | **100% PASS** (`84c47cf`, ready for merge) | `616f4c1` -> `84c47cf` | `18712df` -> current | Live L40 Ollama `0.40.21` verification (`stackhand-qwen38-27b:q8` **COMPATIBLE, I09 + I10 100% PASS** — 9/9 tool calls accepted, 0 rejected! Both required `host.load_peaks.window` AND optional `anyOf` `host.log_errors.window` parsed as real JSON `dict`s with 0-char render diff & 0-token delta, -764 tokens saved per turn, 13/13 live Arize Phoenix traces indexed; `qwen36-35b-a3b.json` preserved intact). **`713 passed` full repo (`171` in `pytests/inference/`), `ruff`/`mypy` clean.** | None for `I-5`! (`Qwen3.6-35B-A3B` stock incompatibility handled under Root `RD-006` in CP4). |
| I-6 (Part 1) | I11–I12 (local + E05) | Merged (`main`) | `49f44e1` | `bc99b23` | `stackhand/inference/baseline.py` (CLI + lazy re-exports), exact U13 R-7 percentile parity, strict Invariant 6 measured-GPU-only cost (`$0.50/h` RD-003), comparability validator, 4-regime ADR 008 evaluator (`RD-006`), real `E05` CLI integration (`586 passed`). | **CP4 Live Part 2 (`I-6` Rows 6–7 & ADR 008 canon entry):** Live L40 I11/E17 runs + controlled `RD-006` `stackhand-qwen36-35b-a3b:q8-r38` gate + joint ADR 008 entry in `docs/canon/decisions.md` with Senior E + `canon-reviewer`. |

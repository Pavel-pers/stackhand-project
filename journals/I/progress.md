# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Phase:** `I-6` Part 1 (`docs/plans/I/I-6-baseline.md`: deterministic I11/I12 latency, GPU-cost, comparability & ADR 008 analyzer + live `E05` CLI integration) — **READY FOR MERGE TO `main`** (awaiting Root merge + `H-P4` post-`$ref` live re-check trigger & CP4 live `I-6` Part 2 / ADR 008!)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `8d5f9e1` (includes `U-P5`, `E-F04`, `A-04`, `I-5`, `H-P2`)
- **Active coder:** None (Phase I-6 Part 1 coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `49f44e1` (`49f44e1b6ed22836b75b3831c76ddf991813f96a`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1 | I01–I03 | Merged (`2493df8`) | `82a1e6f` | `0391718` | All 7 invariants & 9 acceptance rows (`45 passed`). Live L40 checks closed in I-5. | SDK 4-loss re-check → any SDK bump. |
| I-2 | I04–I05 (local) | Merged (`867f027`) | `4394072` | `0dbeda7` | Both Modelfiles, `SHA256SUMS`, Ollama `0.40.21` renderers, verified GGUF tokenizer, `57344`/`57345` gates, H02 counter (`231 passed`). Live calibration closed in I-5 (`0-char`, `0-token`). | None. |
| I-3 | I05, I07–I08 | Merged (`e710eb4`) | `ea946b1` | `da8c7f9` | `TurnRunner`/`run_turn`, two-phase A06 admission, single `network` retry, Stop, `RunBuildIdentity`, `JournalStoreTurnObserver` (`307 passed`). Live A06 graph closed in `A-03`. | None. |
| I-4 | I06 + interfaces | Merged (`de44c12`) | `faaad11` | `ea0587b` | `ScriptedAttemptClient`, `ScriptedProvenance`, `scripted_examples`, all 6 invariants & 12 rows (`402 passed`). A06 closed in `A-03`; **`E05` CLI integration CLOSED in `I-6` Part 1 (`49f44e1`)!** | None! |
| I-5 | I04–I05 (stand), I09–I10 | Merged (`a82e588`) | `616f4c1` | `18712df` | Live L40 Ollama `0.40.21` verification (`stackhand-qwen38-27b:q8` **COMPATIBLE**, `stackhand-qwen36-35b-a3b:q8` **INCOMPATIBLE** under `RENDERER qwen3.5`), 0-char & 0-token calibration on 12/12 calls (`57,344==57,344`), 12/12 Phoenix traces, I10 catalog/20-read/add-server isolation (`513 passed`). | Post-`H-P4` live re-check of `host.load_peaks` `$ref` inlining on `stackhand-qwen38-27b:q8` once `H-P4` merges. |
| I-6 (Part 1) | I11–I12 (local + E05) | Ready for merge | `49f44e1` | current | `stackhand/inference/baseline.py` (CLI + PEP 562 lazy re-exports): event dedup, logical vs physical accounting, I11 latency (minimal 4-call, typical 5–7 call, session + user wait, missing-end handling, bit-for-bit U13 parity), strict Invariant 6 measured-GPU-only cost (`$0.50/h` RD-003, missing tariff, partial coverage, separate engine compute durations), series integrity & two-cycle comparability validator, 4-regime ADR 008 evaluator (`RD-006` single-compatible + flagged-diagnostic support, §7.3 `auto_rollback=False`), real `E05` CLI & `run_system_i06_scenario` integration (`I-4` Row 12 & `I-6` Row 5 CLOSED!). **`586 passed` full repo (`168` in `pytests/inference/`), `ruff`/`mypy` clean.** | **CP4 Live Part 2 (`I-6` Rows 6–7 & ADR 008 canon entry):** Live L40 I11 measurements over seeded E09/E12/U13, live E17 canonical `Qwen3.8-27B` + controlled `RD-006` `stackhand-qwen36-35b-a3b:q8-r38` (or flagged diagnostic) comparison, and joint ADR 008 entry in `docs/canon/decisions.md` with Senior E + `canon-reviewer`. |

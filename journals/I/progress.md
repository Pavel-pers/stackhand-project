# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Milestone:** Phase `I-6 Part 2b` (`I12` — Independent `E17 + I11` Reconciliation & Draft Joint ADR 008) — **COMPLETE, READY FOR MERGE TO `main`** (**ALL 6 Group I Phases `I-1..I-6` / `I01..I12` COMPLETE!**)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `18c0867` (includes merged `E-F07` CP4-baseline `runs/e17-*` & `runs/e18-*`)
- **Active coder:** None (Phase `I-6 Part 2b` coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `0cb11f6` (`0cb11f6fd75b517cfe25a013a5b855e6a884cb5a`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1..I-4 | I01–I08 | All Merged | `82a1e6f`..`faaad11` | `0391718`..`ea0587b` | All CP1 invariants & cross-group checks (`A03`/`A06`, `H01`/`H02`, `U02`–`U05`, `E05`). | SDK 4-loss re-check → any SDK bump. |
| I-5 + Post-`H-P4` + I-5b (`RD-006`) | I04–I05, I09–I10 | All Merged (`a82e588`, `84c47cf`, `f8ba3a0`) | `616f4c1`, `84c47cf`, `9ca134b` | `18712df`, `e3e0c24`, `d517826` | `stackhand-qwen38-27b:q8` (`fc2c2411...`) **100% PASS**; `stackhand-qwen36-35b-a3b:q8-r38` (`80ca873d...`) **100% protocol/calibration/VRAM PASS** (`i6_comparable_pair_ready=True`); stock `qwen36-35b-a3b:q8` preserved as incompatible under `RENDERER qwen3.5`. | Closed! |
| I-6 (Part 1) | I11–I12 (local + E05) | Merged (`main`) | `49f44e1` | `bc99b23` | `stackhand/inference/baseline.py`, U13 R-7 parity, strict Invariant 6 GPU cost, comparability validator, 4-regime ADR 008, real `E05` CLI closure. | Closed! |
| I-6 (Part 2a — `I11`) | Hardware `gpu_sampler.py` + live `I11` two-path | Merged (`61d4526`) | `3de1e31` | `70fd365` | `HardwareGpuSampler` (`nvidia_smi_l40_100ms`), `TurnRunner(gpu_sampler=...)`, live 16-session / 99-attempt two-path baseline (`100%` Phoenix spans & HW GPU coverage, `12/12` U13↔I11 parity). | Closed! |
| **I-6 (Part 2b — `I12` & Draft Joint ADR 008)** | Independent `E17 + I11` reconciliation + ADR 008 draft | **Ready for merge** | `0cb11f6` | current | Native E17 hardening in `baseline.py` (`build_i12_adr008_analysis`, CLI `adr008`, sanitizer); **`440/440` cross-audit checks matched (`0` unexplained discrepancies)** vs `runs/e17-*` & `e17-r1-comparison-qwen38-vs-qwen36.json`; **`1,060/1,060` live E17 calls with `0` token drift**; persisted `models/inference/stand_reports/adr008_baseline_analysis.{json,md}` (`assert_no_secrets`, 0 public IPs, 0 personal paths); backwards-compatible `.startswith(REJECTED_ACTION_MARKER)` for Group A bugfix wave; **`900 passed` full repo (`208/208` in `pytests/inference/`), `ruff`/`mypy` clean.** | Canon branch `canon-I-adr008` + `canon-reviewer` + Senior E co-sign into `docs/canon/decisions.md` upon Root go-ahead; remaining 4/5 repeats & 155/215 27B leaves + §8.2 post-tune comparison wave as directed by Root. |

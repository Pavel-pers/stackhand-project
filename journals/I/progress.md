# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Milestone:** Phase `I-6 Part 2a` (`I11` — Uniform Hardware GPU Sampler + Live Two-Path Baseline Measurement on Both Comparable Builds) — **COMPLETE, READY FOR MERGE TO `main`** (exclusive L40 slot released cleanly for Group E `E17`!)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `b11bd0e` (CP3 pushed, all U/A/H 100% complete)
- **Active coder:** None (Phase `I-6 Part 2a` coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `3de1e31` (`3de1e31fb8ea1813c41950cbd457dad5b3e5d065`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1..I-4 | I01–I08 | All Merged | `82a1e6f`..`faaad11` | `0391718`..`ea0587b` | All CP1 invariants & cross-group checks (`A03`/`A06`, `H01`/`H02`, `U02`–`U05`, `E05`). | SDK 4-loss re-check → any SDK bump. |
| I-5 + Post-`H-P4` + I-5b (`RD-006`) | I04–I05, I09–I10 | All Merged (`a82e588`, `84c47cf`, `f8ba3a0`) | `616f4c1`, `84c47cf`, `9ca134b` | `18712df`, `e3e0c24`, `d517826` | `stackhand-qwen38-27b:q8` (`fc2c2411...`) **100% PASS**; `stackhand-qwen36-35b-a3b:q8-r38` (`80ca873d...`) **100% protocol/calibration/VRAM PASS** (`i6_comparable_pair_ready=True`); stock `qwen36-35b-a3b:q8` preserved as incompatible under `RENDERER qwen3.5`. | Closed! |
| I-6 (Part 1) | I11–I12 (local + E05) | Merged (`main`) | `49f44e1` | `bc99b23` | `stackhand/inference/baseline.py` (U13 R-7 parity, strict Invariant 6 GPU cost, comparability, 4-regime ADR 008, real `E05` CLI closure). | Closed! |
| **I-6 (Part 2a — `I11`)** | Hardware `gpu_sampler.py` + live `I11` two-path baseline | **Ready for merge** | `3de1e31` | current | `HardwareGpuSampler` (`nvidia_smi_l40_100ms`, monotonic skew-free clipping) wired into `TurnRunner(gpu_sampler=...)` + `JournalStore` `gpu_ns`. Live 16-session / 99-attempt two-path run on `web-01` & `srv-1c` (0 mutations): **`qwen38-27b`** minimal P50/P95 `60.14s`/`64.46s` (`<=120s` PASS, `5/5` canonical 4-call, `100%` min validity), typical `128.47s`/`138.23s`, overall validity `97.62%`, hardware GPU `348.11s` (`$0.0483 @ $0.50/h`), `31/31` traces (`42/42` spans) in Phoenix; **`qwen36-35b-a3b-r38`** minimal P50/P95 `58.48s`/`68.95s` (`<=120s` PASS, `1/5` 4-call due to `call_count_zero` retries), typical `92.37s`/`112.13s`, overall validity `75.44%` (13× `call_count_zero`, `8/8` recovered via A-02 diagnostics), hardware GPU `127.20s` (`$0.0177 @ $0.50/h`), `32/32` traces (`57/57` spans) in Phoenix; **12/12 U13 ↔ I11 parity PASS**; persisted `models/inference/stand_reports/i11_live_paths.json` (`assert_no_secrets` & 0 public IPs PASS). **`872 passed` full repo (`203/203` in `pytests/inference/`), `ruff`/`mypy` clean.** | **Final Milestone (`I-6 Part 2b` — `I12` + ADR 008):** Combine `I11` + Group E live `E17` cycles via `stackhand.inference.baseline compare` and author joint ADR 008 in `docs/canon/decisions.md` with Senior E + `canon-reviewer`! |

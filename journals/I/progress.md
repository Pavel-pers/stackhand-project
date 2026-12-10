# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Milestone:** Phase `I-7` (Audit Refactoring, Markdown Upsert Safety & Public IP Hygiene) — **COMPLETE, READY FOR MERGE TO `main`** (all 6 core phases `I-1..I-6` + audit refactor `I-7` complete!)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `47be4a7` (includes `H-P8`, `A-09`, `U-P9` audit refactors)
- **Active coder:** None (Phase `I-7` coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `0b87201` (`0b8720162214d4ecfb0592f17f245b03729d9ba1`, merging `e7c83ae` + `main@47be4a7`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1..I-4 | I01–I08 | All Merged | `82a1e6f`..`faaad11` | `0391718`..`ea0587b` | All CP1 invariants & cross-group checks (`A03`/`A06`, `H01`/`H02`, `U02`–`U05`, `E05`). | SDK 4-loss re-check → any SDK bump. |
| I-5 + Post-`H-P4` + I-5b (`RD-006`) | I04–I05, I09–I10 | All Merged | `616f4c1`, `84c47cf`, `9ca134b` | `18712df`, `e3e0c24`, `d517826` | `stackhand-qwen38-27b:q8` **100% PASS**; `stackhand-qwen36-35b-a3b:q8-r38` **100% protocol/calibration/VRAM PASS** (`i6_comparable_pair_ready=True`). | Closed! |
| I-6 (Parts 1, 2a, 2b) | I11–I12 & Draft ADR 008 | All Merged (`main`) | `49f44e1`, `3de1e31`, `0cb11f6` | `bc99b23`, `70fd365`, `5bcc394` | `baseline.py`, `gpu_sampler.py`, live `I11` two-path baseline, `440/440` `E17 + I11` cross-audit (`0` discrepancies, `1,060/1,060` 0-drift tokens), draft joint ADR 008 (`adr008_baseline_analysis.{json,md}`). | Canon ADR 008 branch (`canon-I-adr008`) + post-tune delta wave as directed by Root. |
| **I-7 (Audit Refactor & Hygiene)** | `_artifacts.py`, IP cleanup, targeted dedup | **Ready for merge** | `0b87201` (`e7c83ae`) | current | Created `stackhand/inference/_artifacts.py` (`upsert_markdown_section`, unified `assert_artifact_clean` incl. JSON-escaped Windows path fix, strict `parse_ollama_ps_entry`); wired all 3 README writers & sanitizers; sanitized `probe_source` -> `"ssh:gpu-host"` & stripped ALL real stand public IPs across `stackhand/inference/`, `models/inference/`, `pytests/inference/` (`0 matches` grep-verified, 0 metric/digest changes); extracted `_make_preflight_record`/`_make_finished_record` in `turn.py`; unified `build_calibration_cases(..., think_override=...)` & removed `_build_cases_with_optional_think`; cached `__getattr__` in `globals()`; narrowed `step: PreflightStep`; removed dead `_is_mark` & empty `models/inference/.gitkeep`; **`950 passed` full repo (`217/217` in `pytests/inference/`), `ruff`/`mypy` 0 errors.** | None (100% complete). |

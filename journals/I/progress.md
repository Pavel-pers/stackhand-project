# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Milestone:** Wave `I-8` (Independent `I12` Reconciliation for `e19-a10` Full Paired R1 + R2 Leader Cycle & ADR 008 Sign-Off) — **COMPLETE, READY FOR MERGE TO `main`**
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `509cca0` (`eval(e19-a10): commit 27B R1+R2 (401 units), E18 release package, canary & Stand I cleanup audit`)
- **Active coder:** None (Wave `I-8` coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `c0cce5b` (`c0cce5b4c4b0840b70c1d4b00862cc180125d1ef`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1..I-4 | I01–I08 | All Merged | `82a1e6f`..`faaad11` | `0391718`..`ea0587b` | All CP1 invariants & cross-group checks (`A03`/`A06`, `H01`/`H02`, `U02`–`U05`, `E05`). | SDK 4-loss re-check → any SDK bump. |
| I-5 + Post-`H-P4` + I-5b (`RD-006`) | I04–I05, I09–I10 | All Merged | `616f4c1`, `84c47cf`, `9ca134b` | `18712df`, `e3e0c24`, `d517826` | `stackhand-qwen38-27b:q8` **100% PASS**; `stackhand-qwen36-35b-a3b:q8-r38` **100% protocol/calibration/VRAM PASS** (`i6_comparable_pair_ready=True`). | Closed! |
| I-6 (Parts 1, 2a, 2b) | I11–I12 & Draft ADR 008 (`e17`) | All Merged (`main`) | `49f44e1`, `3de1e31`, `0cb11f6` | `bc99b23`, `70fd365`, `5bcc394` | `baseline.py`, `gpu_sampler.py`, live `I11` two-path baseline, `440/440` `E17 + I11` cross-audit (`0` discrepancies, `1,060/1,060` 0-drift tokens), draft joint ADR 008 (`adr008_baseline_analysis.{json,md}`). | Superseded by `e19-a10` Wave `I-8` while preserving `e17` reports intact. |
| I-7 (Audit Refactor & Hygiene) | `_artifacts.py`, IP cleanup, targeted dedup | Merged (`main`) | `0b87201` (`e7c83ae`) | `422cdd0` | Shared `_artifacts.py`, `0` real stand public IPs across code/reports/tests, `turn.py`/`context.py`/`__init__.py` dedup; `950 passed`, `217/217` `pytests/inference/`. | Closed! |
| **I-8 (`e19-a10` I12 Reconciliation)** | Independent `I12` audit on `e19-a10` (`401` + `215` units) & ADR 008 update | **Ready for merge** | `c0cce5b` | current | **`729/729` cross-audit checks matched (`0` unexplained discrepancies)** vs `summary.json` (`140+140`), `adr008-evidence.json` (`393`), `kt4-budgets.json` (`56`); single-digest (`fc2c2411…` / `80ca873d…`, `0` violations); **`2,473/2,473` exact live token parity**; strict Invariant 6 partial GPU honesty (`1,479/1,481` 27B R1+R2 `known=$4.18`, R1 `986/988` `known=$2.80`, R2 `493/493` `$1.38`; 35B R1 `996/996` `$0.72`, `3.89×` ratio); preserved `e17` artifacts untouched; saved sanitized `adr008_e19_a10_analysis.{json,md}` + idempotent README upsert; **`219/219` `pytests/inference/` (`1,117 passed` repo), `ruff` & `mypy` (30 files) 0 errors.** | Remaining 29 R2 27B leaves & R3..R5 via `--resume` in next GPU window; Repeat-1 judge human spot-check; E18 release run; canon ADR 008 merge (`docs/canon/decisions.md`). |

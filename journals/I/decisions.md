# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.
- **Root RD-006 (`a82e588`):** `stackhand-qwen38-27b:q8` is the primary canonical §4.4/ADR-009-compliant candidate; stock `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) is empirically incompatible; at CP4 test an isolated single-variable tag `stackhand-qwen36-35b-a3b:q8-r38` (`RENDERER qwen3.8`) gated by `I-5` (or else record clearly flagged diagnostic-only comparison alongside canonical `Qwen3.8-27B`).

## Group I Implementation Decisions

### ID-001 · Phase I-1 Public API, Boundary Fixes & Local ID Origin (`2026-12-10`)
- `stackhand/inference/{types,codec,client,__init__}.py`. Fixed 5 pinned SDK boundary issues; local ID origin tracked in `additional_kwargs["ollama_local_tool_call_ids"]`; partial usage keeps missing fields `None` and `usage_metadata=None`.

### ID-002 · Phase I-2 Modelfiles, Exact Ollama `v0.40.21` Renderers, Verified GGUF Tokenizer & Budget Gate (`2026-12-10`)
- `models/inference/{qwen38-27b,qwen36-35b-a3b}.Modelfile`, `SHA256SUMS`, `metadata/SHA256SUMS`, `README.md`; `stackhand/inference/{profiles,renderer,tokenizer,context}.py`. 100% token-ID parity vs stdlib GGUF BPE reference; `load_text_token_counter` verified with `Observation.bounded`; exact `57344`/`57345` gates.

### ID-003 · Phase I-3 `run_turn`, Two-Phase Atomic A06 Admission, `JournalStoreTurnObserver` & `RunBuildIdentity` (`2026-12-10`)
- `stackhand/inference/turn.py` (+ `profiles.py`, `client.py`). Two-phase `AttemptAdmission`/`AdmissionPermit`/`SessionCallBudget` (100/400), deadlock-free shared `batch=1` slot, `"local_agent" -> "local"` bridge into SQLite `JournalStore`, `RunBuildIdentity` + `hash_prompt_instruction` + config-vs-manifest drift guard.

### ID-004 · Phase I-4 `ScriptedAttemptClient` (`I06`), Provenance Scrubbing & Executable A/E Examples (`2026-12-10`)
- `stackhand/inference/{scripted,scripted_examples}.py` (+ `types.py`, `turn.py`). Finite FIFO queue on `AttemptClient`, immutable deep-copied snapshots, persisted exhaustion violations (`assert_complete()`), missing-fixture `incomplete` readiness helpers, strict `is_fixture=True` & real-generation metric scrubbing.

### ID-005 · Phase I-5 Live L40 Ollama `0.40.21` Stand Verification, Renderer Calibration & Cross-Group `$ref` Catch (`2026-12-10`)
- `stackhand/inference/stand_check.py`, `pytests/inference/test_stand_check.py`, `models/inference/stand_reports/*`, and calibrated `stackhand/inference/renderer.py` (0-char render diff & 0-token `prompt_eval_count` delta on 12/12 live L40 calls, `57,344==57,344`, 12/12 Phoenix traces). Confirmed `stackhand-qwen38-27b:q8` COMPATIBLE vs `stackhand-qwen36-35b-a3b:q8` INCOMPATIBLE under `RENDERER qwen3.5`, and caught Ollama `0.40.21` `PARSER qwen3.5` `$ref` stringification on `window` (coordinated recursive `$ref` inlining with Senior H for `H-P4`).

### ID-006 · Phase I-6 Part 1 Deterministic Baseline Analyzer, Strict Invariant 6 GPU Cost & `E05` Integration (`2026-12-10`)
- **Module & Lazy Export:** Created `stackhand/inference/baseline.py` (pure stdlib + Group I imports only; CLI `python -m stackhand.inference.baseline {analyze-run, analyze-journal, compare}`) and exposed all symbols via PEP 562 `__getattr__` + `if TYPE_CHECKING:` in `stackhand/inference/__init__.py` (full `mypy` typing, zero circular imports with `stackhand.app`/`stackhand.eval`, zero `runpy` RuntimeWarning).
- **Strict Invariant 6 Measured GPU Occupancy + Separate Engine Durations:** Canonical `GpuCostReport` computes `gpu_seconds * hourly_rate_usd / 3600.0` (default `$0.50/h` RD-003) STRICTLY from explicit uniform measured GPU occupancy fields (`gpu_time_ns`/`gpu_ns`/`gpu_ms`/`gpu_seconds`), returning `total_gpu_seconds=None`/`total_cost_usd=None` with `known_gpu_seconds` & explicit missing reason on partial coverage or mixed measurement sources — NEVER substituting HTTP `elapsed_ns`, Ollama durations, or §3 estimates. Separately exposes `EngineDurationSummary` (`engine_compute_seconds = prompt_eval_duration + eval_duration`, `engine_load_seconds`, `engine_total_seconds`, `is_gpu_occupancy_substitute=False`) for transparent ADR 008 reporting.
- **SQLite Direct Join & U13 Parity:** `load_journal_events` queries `journal_events LEFT JOIN model_dispatch_validations` directly so real-model turns (`model.*.is_fixture=0`) paired with stubbed handle returns (`tool.finished.is_fixture=1`) remain in candidate denominators while scripted model turns (`model.*.is_fixture=1`) are segregated cleanly. Exact R-7 linear interpolation verified bit-for-bit against `stackhand.app.metrics.compute_latency_stats`.
- **§7.3 Precision & 4-Regime ADR 008 Evaluator (`RD-006`):** `evaluate_adr008_decision` enforces IEEE-754 boundary-safe `> 5.0 pp` / `< alert` §7.3 signals (`auto_rollback=False`, `"signal_for_team_review"`), supports `recommended`, `recommended_with_tradeoff`, `recommended_single_compatible` (reading real `models/inference/stand_reports/`), and `deferred`, and renders both Russian §8.1 tables and ADR 008 drafts signed `"группа I"` (with co-author slot `"группа E"`).
- **`E05` Integration Closed:** Verified real `stackhand.eval.runner.run_system_i06_scenario` and `stackhand.eval.cli.main(["run", "--mode", "system", ...])` on `tests/system/infra-failure/01-engine-or-storage-down` (`[Failure("network"), Reply]` -> `is_fixture=True` on both attempts, `candidate_denominator==0`; missing `fixtures/input-A.json` -> `incomplete`, 0 model calls).

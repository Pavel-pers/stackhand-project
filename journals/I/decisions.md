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
- `stackhand/inference/stand_check.py`, `pytests/inference/test_stand_check.py`, `models/inference/stand_reports/*`, and calibrated `stackhand/inference/renderer.py` (0-char render diff & 0-token `prompt_eval_count` delta on 12/12 live L40 calls). Confirmed `stackhand-qwen38-27b:q8` COMPATIBLE vs `stackhand-qwen36-35b-a3b:q8` INCOMPATIBLE under `RENDERER qwen3.5`, and caught Ollama `0.40.21` `PARSER qwen3.5` `$ref` stringification on `window`.

### ID-006 · Phase I-6 Part 1 Deterministic Baseline Analyzer, Strict Invariant 6 GPU Cost & `E05` Integration (`2026-12-10`)
- `stackhand/inference/baseline.py` + PEP 562 lazy re-exports in `stackhand/inference/__init__.py`. Exact U13 R-7 percentile parity, strict Invariant 6 measured-GPU-only cost (`$0.50/h` RD-003) + separate `EngineDurationSummary`, direct SQLite join, IEEE-754 boundary-safe §7.3 signals (`auto_rollback=False`), 4-regime ADR 008 evaluator (`RD-006`), and live `E05` CLI / `run_system_i06_scenario` closure (`I-4` Row 12 + `I-6` Row 5).

### ID-007 · Post-`H-P4` Live L40 I10 100% PASS Verification & Safe Incremental Report Merging (`2026-12-10`)
- **Schema & Parser Closure (`H-P4@a385461`):** Verified live on L40 Ollama `0.40.21` (`stackhand-qwen38-27b:q8`, `run_id=i5-qwen38-27b-435564ef`) that Group H's recursive `#/$defs/...` `$ref` inlining completely resolves Ollama `PARSER qwen3.5` stringification for BOTH required object parameters (`host.load_peaks.window` -> `dict`, `12,811==12,811` tokens, 0-char diff, `dispatch_format_valid=True`) AND optional `anyOf` object parameters (`host.log_errors.window` -> `dict`, `12,829==12,829` tokens, 0-char diff, `dispatch_format_valid=True`), achieving **9/9 accepted tool calls (0 rejected), I10 100% PASS, 13/13 traces indexed live in Arize Phoenix**, and a **-764 token** context reduction on the 26-tool local-agent catalog (`13,575 -> 12,811`) with zero changes needed in `renderer.py`.
- **Guardrails Added (`stand_check.py`):** Added `find_schema_ref_or_defs` (enforced in `verify_i10_catalog_parity` as `no_ref_or_defs_in_wire_tools`), added `optional_window_log_errors` to `verify_i10_local_agent_long_context`, and added `merge_stand_report_with_existing` + `write_stand_reports(..., preserve_existing_candidates=True)` (`--preserve-existing`) so refreshing one candidate preserves previously verified candidate protocols (`qwen36-35b-a3b.json` untouched byte-for-byte) while cleanly regenerating `stand_verification_report.json` and `README.md` with `assert_no_secrets`.

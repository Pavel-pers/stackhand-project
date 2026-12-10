# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.
- **Root RD-006 (`a82e588`):** `stackhand-qwen38-27b:q8` is primary canonical candidate; test isolated single-variable config cycle `stackhand-qwen36-35b-a3b:q8-r38` (`RENDERER qwen3.8`) gated by `I-5` for apples-to-apples CP4 ADR 008 comparison.

## Group I Implementation Decisions

### ID-001 · Phase I-1 Public API, Boundary Fixes & Local ID Origin (`2026-12-10`)
- `stackhand/inference/{types,codec,client,__init__}.py`. Fixed 5 pinned SDK boundary issues; local ID origin tracked in `additional_kwargs["ollama_local_tool_call_ids"]`; partial usage keeps missing fields `None` and `usage_metadata=None`.

### ID-002 · Phase I-2 Modelfiles, Exact Ollama `v0.40.21` Renderers, Verified GGUF Tokenizer & Budget Gate (`2026-12-10`)
- `models/inference/{qwen38-27b,qwen36-35b-a3b}.Modelfile`, `SHA256SUMS`, `metadata/SHA256SUMS`, `README.md`; `stackhand/inference/{profiles,renderer,tokenizer,context}.py`.

### ID-003 · Phase I-3 `run_turn`, Two-Phase Atomic A06 Admission, `JournalStoreTurnObserver` & `RunBuildIdentity` (`2026-12-10`)
- `stackhand/inference/turn.py` (+ `profiles.py`, `client.py`). Two-phase `AttemptAdmission`/`AdmissionPermit`/`SessionCallBudget` (100/400), deadlock-free shared `batch=1` slot, `"local_agent" -> "local"` bridge into SQLite `JournalStore`, `RunBuildIdentity` + `hash_prompt_instruction` + config-vs-manifest drift guard.

### ID-004 · Phase I-4 `ScriptedAttemptClient` (`I06`), Provenance Scrubbing & Executable A/E Examples (`2026-12-10`)
- `stackhand/inference/{scripted,scripted_examples}.py` (+ `types.py`, `turn.py`). Finite FIFO queue, deep-copied snapshots, persisted exhaustion violations, pre-start missing-fixture `incomplete` helpers, strict `is_fixture=True` & real-gen metric scrubbing.

### ID-005 · Phase I-5 Live L40 Ollama `0.40.21` Stand Verification, Renderer Calibration & Cross-Group `$ref` Catch (`2026-12-10`)
- `stackhand/inference/stand_check.py`, `models/inference/stand_reports/*`, calibrated `renderer.py` (0-char diff & 0-token delta). Confirmed `stackhand-qwen38-27b:q8` COMPATIBLE vs stock `stackhand-qwen36-35b-a3b:q8` INCOMPATIBLE under `RENDERER qwen3.5`; caught Ollama `PARSER qwen3.5` `$ref` stringification.

### ID-006 · Phase I-6 Part 1 Deterministic Baseline Analyzer, Strict Invariant 6 GPU Cost & `E05` Integration (`2026-12-10`)
- `stackhand/inference/baseline.py` + PEP 562 lazy re-exports. Exact U13 R-7 percentile parity, strict Invariant 6 measured-GPU-only cost (`$0.50/h` RD-003) + separate `EngineDurationSummary`, direct SQLite join, IEEE-754 boundary-safe §7.3 signals (`auto_rollback=False`), 4-regime ADR 008 evaluator (`RD-006`), and live `E05` CLI closure.

### ID-007 · Post-`H-P4` Live L40 I10 100% PASS Verification & Safe Incremental Report Merging (`2026-12-10`)
- Confirmed `H-P4` recursive `$ref` inlining closed `PARSER qwen3.5` stringification on both required `host.load_peaks.window` and optional `anyOf` `host.log_errors.window` (`9/9` tool calls accepted, 0 rejected, -764 tokens/turn, 13/13 Phoenix traces). Added `find_schema_ref_or_defs` and `merge_stand_report_with_existing` (`--preserve-existing`).

### ID-008 · Phase I-5b (`RD-006`) Controlled Single-Variable `RENDERER qwen3.8` Cycle for `Qwen3.6-35B-A3B` (`2026-12-10`)
- **Non-Destructive Profile & Modelfile:** Added `models/inference/qwen36-35b-a3b-r38.Modelfile` (SHA-256 `b0363f8d...`, single-variable change `RENDERER qwen3.5 -> qwen3.8` at identical verified GGUF `f189cedb...`) and `QWEN36_35B_A3B_R38_PROFILE` (`candidate_id="qwen36-35b-a3b-r38"`, `model_tag="stackhand-qwen36-35b-a3b:q8-r38"`, `renderer="qwen3.8"`, `parser="qwen3.5"`), leaving original `qwen36-35b-a3b.Modelfile`, `qwen38-27b.Modelfile`, `qwen38-27b.json`, and `qwen36-35b-a3b.json` byte-for-byte untouched.
- **Weight-Family Comparable-Pair Gate & Failure Telemetry (`stand_check.py`):** Replaced naive `len(compatible) == len(BUILD_PROFILES)` with `_is_comparable_pair_ready` (verifies each distinct pinned GGUF weight family has a compatible build so keeping the incompatible stock `qwen36-35b-a3b` record does not falsely block `i6_comparable_pair_ready`). Added non-secret failure telemetry (`turn2_decision_kind`, `turn2_format_valid`, `turn2_first_problem_code`, `turn2_reply_content_excerpt`, plus `first_problem_code` / `reply_content_excerpt` on `full_accumulation_20`) and opt-in `--run-i10-on-protocol-compatible` flag (`default=False` preserving strict gate; marks I10 `diagnostic_only=True` if invoked after a Step 4 failure).
- **Empirical Verdict on `stackhand-qwen36-35b-a3b:q8-r38` (`digest=80ca873d...`):**
  - **Protocol / Renderer / Calibration / VRAM:** **100% PASS** — named `think="low"`, 5/5 orchestrator thinking-marker retention, 0-char & 0-token calibration on `short` (`1026==1026`, `2.60s` warm / `2.96s` cold) & `boundary_ok_57344` (`57344==57344`, `7.70s` warm / `18.21s` cold), `57345` 0-POST refusal, 100% 64k VRAM fit (`35.33 / 35.33 GiB`), 13/13 live Phoenix spans, and **~3.5–12× faster** than dense `Qwen3.8-27B`! All intermediate tool calls (`host.now_resources`, `host.load_peaks`, `host.log_errors`, `web.cert_expiry`, `submit`, `confirmation` #1 & #2) passed 100%!
  - **Critical Model Format-Validity Risk (Documented Unvarnished for CP4 / ADR 008):** On terminal `answer(text)` after `<tool_response>`, `Qwen3.6-35B-A3B` frequently emits plain Russian prose (`raw_tool_call_count=0`, `first_problem_code="call_count_zero"`) instead of invoking `<tool_call><function=answer>`: failed Cold Run 1 (`seed=42`), passed Warm Run 2 (`seed=42`), passed only **`1/5`** on a 5-seed diagnostic (`seeds 42..46`, Turn 1 `5/5` vs Turn 2 `1/5` — **5/6 = 83% Turn 2 failure rate**), AND failed `I10` `full_accumulation_20` (`53,775` tok, grounded all 4 facts accurately in prose starting `"answer: По журналу..."` with 0 tool calls). Both tags are now protocol-compatible (`i6_comparable_pair_ready=True`) and ready on L40 for CP4 `I11 + E17` head-to-head comparison quantifying the exact speed-vs-`fmt-json` trade-off for ADR 008!

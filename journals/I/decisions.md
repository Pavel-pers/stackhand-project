# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.

## Group I Implementation Decisions

### ID-001 · Phase I-1 Public API, Boundary Fixes & Local ID Origin (`2026-12-10`)
- **Modules:** `stackhand/inference/{types,codec,client,__init__}.py`.
- **Boundary Fixes (`langchain-core==1.9.2`, `langchain-ollama==1.2.0`, `ollama==0.6.5`, `httpx==0.28.1`):** Fixed native ID overwrite/drop, string `'["cpu"]'` coercion, missing `tool_name` on `ToolMessage`, stripped `additionalProperties: false`, and `follow_redirects=True` default. Local IDs tracked in `additional_kwargs["ollama_local_tool_call_ids"]` and stripped on wire POSTs; partial usage leaves missing fields `None` and `usage_metadata=None`.

### ID-002 · Phase I-2 Modelfiles, Exact Ollama `v0.40.21` Renderers, Verified GGUF Tokenizer & Budget Gate (`2026-12-10`)
- **Artifacts (`models/inference/`):** `qwen38-27b.Modelfile` (`RENDERER qwen3.8`, `PARSER qwen3.5`, SHA-256 `e2ef4ba0...445f`), `qwen36-35b-a3b.Modelfile` (`RENDERER qwen3.5`, `PARSER qwen3.5`, SHA-256 `8318bf98...3252`), `SHA256SUMS`, `metadata/SHA256SUMS`, `README.md`.
- **Modules:** `stackhand/inference/{profiles,renderer,tokenizer,context}.py`. 100% token-ID parity between Rust `tokenizers` and pure-Python stdlib GGUF BPE encoder; `load_text_token_counter` verified with `Observation.bounded`; exact `57344`/`57345` gates.

### ID-003 · Phase I-3 `run_turn`, Two-Phase Atomic A06 Admission, `JournalStoreTurnObserver` & `RunBuildIdentity` (`2026-12-10`)
- **Modules:** `stackhand/inference/turn.py` (+ `profiles.py`, `client.py`). Two-phase `AttemptAdmission`/`AdmissionPermit`/`SessionCallBudget` (100/400), deadlock-free shared `batch=1` slot, `"local_agent" -> "local"` role normalization into SQLite `JournalStore`, `RunBuildIdentity` + `hash_prompt_instruction` + config-vs-manifest drift guard.

### ID-004 · Phase I-4 `ScriptedAttemptClient` (`I06`), Provenance Scrubbing & Executable A/E Examples (`2026-12-10`)
- **Modules:** `stackhand/inference/{scripted,scripted_examples}.py` (+ `types.py`, `turn.py`). Finite FIFO queue on `AttemptClient`, immutable deep-copied `ScriptedAttemptSnapshot`s, persisted exhaustion violations (`assert_complete()`), pre-start missing-fixture `incomplete` helpers (`check_eval_variant_ready`), strict `is_fixture=True` & real-generation metric scrubbing.

### ID-005 · Phase I-5 Live L40 Ollama `0.40.21` Stand Verification, Renderer Calibration & Cross-Group `$ref` Catch (`2026-12-10`)
- **Modules & Reports:** `stackhand/inference/stand_check.py` (intentionally kept out of `stackhand/inference/__init__.py` to prevent circular imports with `stackhand.agents`), `pytests/inference/test_stand_check.py` (14 offline CPU-only MockTransport tests), and live L40 non-secret protocols in `models/inference/stand_reports/{stand_verification_report.json,qwen38-27b.json,qwen36-35b-a3b.json,README.md}`.
- **Local Renderer Calibration (`stackhand/inference/renderer.py`):** Live `_debug_render_only=true` calibration aligned `renderer.py` with Ollama `v0.40.21` Go `api.Tool` / `api.ToolFunctionParameters` / `api.ToolProperty` struct field order, compact sorted-key `formatToolCallArgument`, and Go HTML escaping (`<>&` -> `\u003c\u003e\u0026`), achieving **0-char render diff and 0-token `prompt_eval_count` delta across all 12/12 live L40 calls** (including `short` `1,026==1,026`, `boundary_ok_57344` `57,344==57,344`, and I10 up to `54,539==54,539`) on both tags.
- **Empirical Candidate Compatibility Verdicts (L40 48 GiB, Ollama `0.40.21`, `batch=1`):**
  - **`stackhand-qwen38-27b:q8` (`digest=fc2c2411...`, GGUF SHA-256 verified):** **COMPATIBLE.** 100% GPU VRAM fit @ 64k (`29.72 / 29.72 GiB`, 0 CPU offload); named `think="low"` confirmed in `/api/show` and `_debug_info.rendered_template`; 5/5 orchestrator thinking-marker retention; Russian local-agent chain PASS; `short` (`13.87s`), `57,344` (`65.14s`), `57,345` 0-POST refusal PASS; I10 26-tool progression (all 4 anchor facts grounded at 20 reads / `54,539` tokens in `62.59s`) and long add-server inspector→curator isolation PASS; 12/12 OTel `trace_id`s verified in Arize Phoenix.
  - **`stackhand-qwen36-35b-a3b:q8` (`digest=1f00a0f1...`, GGUF SHA-256 verified):** **INCOMPATIBLE under `RENDERER qwen3.5`.** Fits 100% in 48 GiB VRAM @ 64k (`35.33 / 35.33 GiB`, 0 CPU offload) and is ~4x faster (`short`: `3.59s`, `57,344`: `15.52s`), **but fails two mandatory baseline invariants:** (1) `/api/show` declares boolean-only `thinking.values=[false, true]` and HTTP 200 silently drops `low` guidance; (2) `qwen3.5` drops prior assistant thinking markers after `[Граф]` and user clarification in 5/5 orchestrator cases. I10 skipped per `I-5-stand.md` Step 2; `i6_comparable_pair_ready=False` flagged to Root Agent.
- **Cross-Group Interoperability Catch (`PARSER qwen3.5` + `$ref`):** On live I10 `first_turn`, Ollama `0.40.21`'s `qwen3.5` XML parser returned `host.load_peaks.window` as a JSON string instead of an object because Group H's Pydantic schema emits `"$ref": "#/$defs/Window"` without inline `"type": "object"` (Ollama iterates `prop.Type` and `prop.AnyOf[i].Type` without dereferencing `$ref`). Verified exact `ollama/ollama` `api/types.go` / `qwen3coder.go` behavior and coordinated with Senior H (scheduled recursive `$ref` inlining — including inside `anyOf` for `host.log_errors.window` — into `H-P4`) and Senior A (`schema_validation.py` already compatible).

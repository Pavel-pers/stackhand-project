# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.
- **Root RD-006 (`a82e588`):** `stackhand-qwen38-27b:q8` is primary canonical candidate; single-variable `stackhand-qwen36-35b-a3b:q8-r38` (`RENDERER qwen3.8`) verified for head-to-head CP4 ADR 008 comparison.

## Group I Implementation Decisions

### ID-001..ID-008 (Phases I-1..I-5, Post-`H-P4`, I-6 Part 1, I-5b `RD-006`)
- Core adapter, Modelfiles, Ollama `v0.40.21` renderers, verified GGUF tokenizer, `TurnRunner`, `ScriptedAttemptClient`, live L40 stand verification (`qwen38-27b` 100% PASS, `qwen36-35b-a3b-r38` protocol PASS with terminal-`answer` prose risk, stock `qwen36-35b-a3b` incompatible), and deterministic `baseline.py` analyzer.

### ID-009 · Phase I-6 Part 2a (`I11`) Uniform Hardware GPU Sampler & Live Two-Path Baseline (`2026-12-10`)
- `stackhand/inference/gpu_sampler.py` (`nvidia_smi_l40_100ms`, monotonic skew-free clipping, fail-closed on gaps) + `TurnRunner(gpu_sampler=...)` + `stackhand/inference/i11_runner.py` + `models/inference/stand_reports/i11_live_paths.json` (16 live sessions, 99 physical attempts, 100% Phoenix spans & HW GPU coverage, 12/12 `U13↔I11` parity).

### ID-010 · Phase I-6 Part 2b (`I12`) Independent `E17 + I11` Reconciliation & Draft Joint ADR 008 (`2026-12-10`)
- **Native E17 Schema Hardening (`stackhand/inference/baseline.py`):**
  - Extended `TokenUsageSummary` to verify local `input_tokens` vs server `prompt_eval_count` parity (`1,060/1,060` live E17 calls matched with `0` token drift!).
  - Extended `validate_series_integrity` to audit per-event `prompt_hash` against `manifest["role_prompt_hashes"]` (`"local"` ↔ `"local_agent"` alias) and `manifest.provenance_gate` consistency; both `e17-qwen38-27b` and `e17-qwen36-35b-a3b-r38` passed with `0` violations.
  - Filtered `summary.format_metrics` cleanly to metric rows while preserving strict `value=None` on incomplete scope gaps (`session:err-38`) and added union-of-applicable-variant aggregation & whole-leaf format intersection matching `eval-results.md`.
  - Implemented `build_i12_adr008_analysis`, `render_i12_adr008_markdown`, `render_i12_readme_section`, `write_i12_adr008_artifacts`, `assert_adr008_artifact_clean` (enforcing `assert_no_secrets`, zero raw public IPs, zero personal `/Users/` paths), and CLI `python -m stackhand.inference.baseline adr008`.
- **Reconciled Cross-Audit & Draft Joint ADR 008 (`models/inference/stand_reports/adr008_baseline_analysis.{json,md}`):**
  - **`440/440` cross-audit checks matched (`0` unexplained discrepancies)** against `runs/e17-qwen38-27b/`, `runs/e17-qwen36-35b-a3b-r38/`, and `runs/e17-r1-comparison-qwen38-vs-qwen36.json` (`190/190` comparison checks + all single-run metrics, token sums, HW GPU-seconds, costs @ `$0.50/h`, and latencies).
  - **Preliminary ADR 008 Recommendation (`автор стыка — группа I`, соавтор — `группа E`):** Recommend **`stackhand-qwen38-27b:q8`** (`digest=fc2c2411...`) as primary baseline build (`94.8%` vs `82.6%`/`81.8%` format validity on whole-leaf intersection [`+12.2/+13.0 pp`], `+33..+50 pp` on clarifications & engineer questions, `I11` minimal `P95 = 64.46 s <= 120 s` with `5/5` canonical 4-call & `100%` minimal validity). Explicitly document quality-vs-speed/cost trade-off with **`stackhand-qwen36-35b-a3b:q8-r38`** (`digest=80ca873d...`, `2.5–5.7×` faster & cheaper: `$0.0015` vs `$0.0038` minimal, `70.3 s` vs `398.3 s` `#1 add_server_e2e`, `13/13` `local-handle-choice`/`local-handle-args` on 215/215 R1), document stock `qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) as incompatible, record strict 5-repeat status as `deferred` pending remaining 4/5 repeats & 155/215 27B leaves + human judge spot-check + blocking E18 system gate, and record `< 99%` format validity on BOTH builds as the direct §8.2 trigger for single-variable prompt/context tuning and/or constrained decoding (`auto_rollback=False`, `previous_accepted_build=None`).
- **Backwards-Compatible Group A Bugfix-Wave Alignment:** Updated `stackhand/inference/stand_check.py` (lines 1080, 1091) and `pytests/inference/test_scripted_and_interfaces.py` (line 1065) from strict `== REJECTED_ACTION_MARKER` to `.startswith(REJECTED_ACTION_MARKER)` so Group A's upcoming recency diagnostic suffix passes seamlessly both pre- and post-merge.

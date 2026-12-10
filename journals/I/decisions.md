# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.
- **Root RD-006 (`a82e588`):** `stackhand-qwen38-27b:q8` is primary canonical candidate; single-variable `stackhand-qwen36-35b-a3b:q8-r38` (`RENDERER qwen3.8`) verified for head-to-head CP4 ADR 008 comparison.

## Group I Implementation Decisions

### ID-001..ID-007 (Phases I-1..I-5, Post-`H-P4`, I-6 Part 1)
- Summarized in earlier entries: `stackhand/inference/{types,codec,client,profiles,renderer,tokenizer,context,turn,scripted,scripted_examples,stand_check,baseline}.py`, `models/inference/*.Modelfile`, `models/inference/stand_reports/{qwen38-27b,qwen36-35b-a3b,stand_verification_report}.json`.

### ID-008 · Phase I-5b (`RD-006`) Controlled Single-Variable `RENDERER qwen3.8` Cycle for `Qwen3.6-35B-A3B` (`2026-12-10`)
- Added `models/inference/qwen36-35b-a3b-r38.Modelfile` & `QWEN36_35B_A3B_R38_PROFILE`, weight-family `_is_comparable_pair_ready`, non-secret failure telemetry, and opt-in `--run-i10-on-protocol-compatible`. Unlocked `i6_comparable_pair_ready=True` while transparently documenting `Qwen3.6-35B-A3B`'s terminal-`answer` `call_count_zero` prose risk.

### ID-009 · Phase I-6 Part 2a (`I11`) Uniform Hardware GPU Sampler & Live Two-Path Baseline (`2026-12-10`)
- **Uniform Hardware GPU Occupancy Sampler (`stackhand/inference/gpu_sampler.py`, re-exported from `stackhand.inference`):**
  - `GPU_MEASUREMENT_SOURCE = "nvidia_smi_l40_100ms"`, `GpuSample`, `GpuIntervalMeasurement`, `GpuSamplerProtocol`, `parse_nvidia_smi_line`, `integrate_gpu_samples`, `HardwareGpuSampler.for_ssh(...)` & injectable `line_stream`.
  - Integrates `active_gpu_time_ns` (`gpu_util_pct >= 1%`) and `util_weighted_gpu_time_ns` strictly over **local arrival `time.monotonic_ns()` intervals** clipped to `[start_monotonic_ns, end_monotonic_ns]`, eliminating macOS↔L40 NTP clock skew while failing closed (`complete=False`, `gpu_ns=None`) on missing/gapped samples (never fabricating GPU time).
  - Wired cleanly via `TurnRunner(gpu_sampler=...)` & `ModelFinishedRecord.gpu_time_source` (scrubbed to `None` on `is_fixture=True` and incomplete measurements), populating real hardware `gpu_ns` straight into SQLite `JournalStore` so both Group U `U13` (`compute_resource_stats`) and Group I `I11` (`compute_gpu_cost`) share 100% identical numbers.
- **Live Two-Path Baseline (`stackhand/inference/i11_runner.py`, persisted `models/inference/stand_reports/i11_live_paths.json`):**
  - Executed 16 live sessions / 99 physical attempts (`5` minimal `web-01` + `3` typical `web-01` & `srv-1c` per build, zero stand mutations, stand overlay IPs `10.0.1.11`/`10.0.1.12` mapped in read-only `HostReader` so zero public DO IPs leak into prompts/journal/traces/reports).
  - **Empirical Hardware Validation:** Measured `nvidia-smi -lms 100` active GPU-s tracked Ollama engine compute (`prompt_eval_duration + eval_duration`) within `0.5%` on dense `qwen38-27b` (`348.11 s` vs `349.88 s`) and within `7.5%` on MoE `qwen36-35b-a3b-r38` (`127.20 s` vs `137.44 s`), validating hardware accuracy while strictly honoring Invariant 6 (never substituting engine timings for GPU occupancy).
  - **Key ADR 008 Trade-Off Measured End-to-End:** Both candidates pass the §3.2 minimal-path `P95 <= 120 s` target (`qwen38-27b`: `64.46 s`; `qwen36-35b-a3b-r38`: `68.95 s`). `qwen36-35b-a3b-r38` is ~2.1× faster per attempt (`3.92 s` vs `8.32 s` P50) and ~2.74× cheaper in hardware GPU cost (`$0.0015` vs `$0.0038` minimal; `$0.0034` vs `$0.0098` typical @ `$0.50/h`), **but** its `call_count_zero` prose rejections (`75.44%` validity vs `97.62%` / `100%` minimal on `qwen38-27b`) triggered retry diagnostics on `7/8` runs, causing `qwen38-27b` to actually beat `qwen36-35b-a3b-r38` on minimal P95 (`64.46 s` vs `68.95 s`) while `qwen36-35b-a3b-r38` remained faster on the 2-host typical path (`92.37 s` vs `128.47 s` P50).
  - **Integration Note Passed to Group E (`E17`):** When constructing `WorkGraphDeps(journal=journal, ...)`, pass `observer=None` (matching `production.py`) so `local_agent`'s `compose_turn_observers` never duplicates `JournalStoreTurnObserver` inside a nested `CompositeTurnObserver`.

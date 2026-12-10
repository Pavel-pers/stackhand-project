# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.
- **Root RD-006 (`a82e588`):** `stackhand-qwen38-27b:q8` is primary canonical candidate; single-variable `stackhand-qwen36-35b-a3b:q8-r38` (`RENDERER qwen3.8`) verified for head-to-head CP4 ADR 008 comparison.

## Group I Implementation Decisions

### ID-001..ID-010 (Phases I-1..I-6, Post-`H-P4`, I-5b `RD-006`, `I11`, `I12` & Draft Joint ADR 008)
- Full inference adapter, Modelfiles, Ollama `v0.40.21` renderers, verified GGUF tokenizer, `TurnRunner`, `ScriptedAttemptClient`, live L40 stand verification (`qwen38-27b` & `qwen36-35b-a3b-r38`), uniform hardware `HardwareGpuSampler`, live `I11` two-path baseline, `440/440` `E17 + I11` reconciliation (`0` discrepancies, `1,060/1,060` 0-drift tokens), and draft joint ADR 008 (`adr008_baseline_analysis.{json,md}`).

### ID-011 · Phase I-7 Shared `_artifacts.py`, Upsert Safety, Public IP Hygiene & Targeted Deduplication (`2026-12-10`)
- **Shared Artifact Module (`stackhand/inference/_artifacts.py`):**
  - `upsert_markdown_section(...)`: replaces ONLY target paired marker block (`<!-- X --> ... <!-- X_END -->`) and cleanly upgrades legacy single-marker blocks without touching sibling sections above or below. Wired across all 3 README writers (`stand_check.py`, `i11_runner.py`, `baseline.py`) and updated `models/inference/stand_reports/README.md` with paired markers (+8/-0 lines, keeping `## Supplemental RD-006 ...` outside `I5_END`).
  - `assert_artifact_clean(...)`: unified single sanitizer combining `assert_no_secrets`, PEM markers, explicit `forbidden_public_ips`, global IPv4 detection (`ipaddress.IPv4Address.is_global`), and personal path detection (fixing JSON-escaped `C:\\Users\\` via `[A-Za-z]:\\{1,2}Users\\{1,2}`). Existing `assert_report_no_public_ips_or_secrets` and `assert_adr008_artifact_clean` kept as thin backwards-compatible wrappers; `write_stand_reports`, `run_stand_verification`, and `merge_stand_report_with_existing` now enforce it too.
  - `parse_ollama_ps_entry(...)`: unified `/api/ps` parsing across `stand_check.py` and `i11_runner.py` with strict `type(x) is int and x >= 0` (rejecting `bool`) and `full_vram_fit = (vram >= size > 0)`.
- **Zero Real Public Stand IPs Across Group I:** Sanitized `stand_check.py` `probe_source` to `"ssh:gpu-host"` and CLI help to `ubuntu@<gpu-host>`, replaced real stand IPs in unit tests (`test_baseline_analysis.py`, `test_i11_runner.py`) with synthetic global IPs (`93.184.216.34..36`), and surgically updated ONLY the 46 `"probe_source": "ssh:ubuntu@62.169.158.50"` -> `"ssh:gpu-host"` entries across `models/inference/stand_reports/{qwen38-27b,qwen36-35b-a3b,qwen36-35b-a3b-r38,stand_verification_report}.json` (zero metric/digest/SHA-256 changes; grep audit = `0` matches).
- **Targeted Deduplication & Polish:** Extracted `_make_preflight_record` & `_make_finished_record` in `turn.py`; added `_UNSET`-backed `think_override` to `context.build_calibration_cases` and deleted duplicate `_build_cases_with_optional_think` in `stand_check.py`; cached lazy `__getattr__` lookups in `globals()` in `__init__.py`; narrowed `step: PreflightStep` in `types.py`; removed dead `_is_mark` in `gguf_reference.py` and empty `models/inference/.gitkeep`.

<!-- I5_STAND_CHECK_SECTION -->

# Phase I-5 Live L40 Ollama `0.40.21` Stand Verification Protocol (I04/I05, I09, I10)

- **Executed (UTC):** `2026-12-10T06:55:21.281625Z` → `2026-12-10T07:01:22.690938Z`
- **Stand config (`U12`):** `env=eval`, `ollama_base_url=http://127.0.0.1:11434`, `tracing_enabled=True`, `phoenix_otlp_endpoint=http://127.0.0.1:6006/v1/traces`, `batch=1`, `seed=42`
- **Client versions:** `httpx=0.28.1`, `langchain-core=1.9.2`, `langchain-ollama=1.2.0`, `ollama=0.6.5`, `pydantic=2.14.4`, `python=3.12.3`, `sqlalchemy=2.1.10`, `tokenizers=0.23.3`
- **Compatible candidates:** `['qwen38-27b', 'qwen36-35b-a3b-r38']`
- **I-6 two-candidate comparison ready:** `True`

## Candidate Summary Matrix

| Candidate | Tag | Digest (prefix) | Renderer | `thinking.values` | `think="low"` | Orch 5-case | Calib (`short`/`57344`/`57345`) | VRAM Fit @ 64k | I10 | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| `qwen38-27b` | `stackhand-qwen38-27b:q8` | `fc2c2411d9ff…` | `qwen3.8` | `[false, "low", "medium", "xhigh"]` | PASS | PASS | CLOSED | 100% VRAM (29.72/29.72 GiB, ctx=65536) | PASS | **COMPATIBLE** |
| `qwen36-35b-a3b` | `stackhand-qwen36-35b-a3b:q8` | `1f00a0f1fdfe…` | `qwen3.5` | `[false, true]` | FAIL | FAIL | DIAG-ONLY (MATCH) | 100% VRAM (35.33/35.33 GiB, ctx=65536) | SKIPPED (incompatible) | **INCOMPATIBLE** |
| `qwen36-35b-a3b-r38` | `stackhand-qwen36-35b-a3b:q8-r38` | `80ca873daa26…` | `qwen3.8` | `[false, "low", "medium", "xhigh"]` | PASS | PASS | CLOSED | 100% VRAM (35.33/35.33 GiB, ctx=65536) | FAIL | **COMPATIBLE** |

## Candidate: `qwen38-27b` (`stackhand-qwen38-27b:q8`)

- **Verdict:** `COMPATIBLE`
- **Run ID:** `i5-qwen38-27b-435564ef`
- **Ollama Version:** `0.40.21` (expected `0.40.21`)
- **Runtime Tag Digest:** `fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b`
- **Build Hash (`model_hash`):** `9439e81db51c9ee50292593eacfeea1007b57b7dc96f8162c1a7a798fb230a9e`
- **GGUF:** `Qwen3.8-27B-Q8_0.gguf` (28595758336 / 28595758336 bytes), expected SHA-256 `33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7`, SSH SHA-256 match=`True`, Ollama blob SHA-256 match=`True`
- **Modelfile:** `models/inference/qwen38-27b.Modelfile` (SHA-256 `e2ef4ba0d86d59c831cc080254895f28afb24fe65feaea4ade7c9fae9e87445f`)
- **Renderer / Parser:** `qwen3.8` / `qwen3.5` (`serving_context_length=65536`)

### Render & Token Calibration — Baseline (`think="low"`)

| Case | Render Exact Match | Local `input_tokens` | Server `prompt_eval_count` | `eval_count` | Client `elapsed_s` | Engine `total_s` | `/api/ps` VRAM / Total (GiB) |
|---|---|---:|---:|---:|---:|---:|---|
| `short` | `True` | 1026 | 1026 | 345 | 31.08 | 29.09 | 29.72 / 29.72 (ctx=65536) |
| `boundary_ok_57344` | `True` | 57344 | 57344 | 659 | 77.95 | 73.08 | 29.72 / 29.72 (ctx=65536) |
- **Overflow `57345`:** `passed=True`, `outcome={'type': 'NotSent', 'reason': 'context_overflow', 'input_tokens': 57345, 'attempts_sent': 0}`, `admission_requests=0`, `http_posts_sent=0`, `journal_preflight=True`, `graph_close_reason=internal_error`

### I10 Long-Context Verification

- **Catalog parity:** `passed=True` (`host`-only=17 tools, `host`+`web`=22 tools, `web.cert_expiry` web-only=`True`, `additionalProperties: false` preserved=`True`, zero `$ref`/`$defs`=`True`)

| Local Agent Stage (26 tools) | Local `input_tokens` | Server `prompt_eval_count` | `eval_count` | Client `elapsed_s` | Action | Valid |
|---|---:|---:|---:|---:|---|---|
| `first_turn` | 12811 | 12811 | 227 | 26.68 | `host.load_peaks` | `True` |
| `optional_window_log_errors` | 12829 | 12829 | 302 | 19.92 | `host.log_errors` | `True` |
| `mid_accumulation_10` | 33250 | 33250 | 82 | 29.91 | `web.cert_expiry` | `True` |
| `full_accumulation_20` | 53775 | 53775 | 789 | 80.19 | `answer` | `True` |
| `overflow_guard` | 73883 | None | None | NULL | `context_overflow` | `True` |

- **Long add-server:** `passed=True`, `inspector_handoff_done=True`, `accepted_tags=['host', 'web', 'docker']`, `curator_remark_applied=True`, `curator_revised_card_ok=True`, curator isolation all passed=`True`

### Journal & OTel Trace Linkage

- **SQLite event counts:** `{"model.finished": 11, "model.preflight": 2, "model.started": 11, "session.closed": 2, "session.opened": 2, "tool.finished": 9, "tool.started": 9}`
- **Recorded live attempts:** `11`, with non-null `trace_id`: `11`

## Candidate: `qwen36-35b-a3b` (`stackhand-qwen36-35b-a3b:q8`)

- **Verdict:** `INCOMPATIBLE`
- **Run ID:** `i5-qwen36-35b-a3b-cd6f8d36`
- **Ollama Version:** `0.40.21` (expected `0.40.21`)
- **Runtime Tag Digest:** `1f00a0f1fdfef84a3b7d908077681ef7f2c15a9c19b1c6f262b1f36e6e951af1`
- **Build Hash (`model_hash`):** `7328c0475ec9717051a5a9acb5ff6125c2177b1676d4eeba2f8066d0945a8d61`
- **GGUF:** `Qwen3.6-35B-A3B-Q8_0.gguf` (36903139616 / 36903139616 bytes), expected SHA-256 `f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570`, SSH SHA-256 match=`True`, Ollama blob SHA-256 match=`True`
- **Modelfile:** `models/inference/qwen36-35b-a3b.Modelfile` (SHA-256 `8318bf98a1a9617d3edb5937f34c5be02653838113688922cc324b76360f3252`)
- **Renderer / Parser:** `qwen3.5` / `qwen3.5` (`serving_context_length=65536`)
- **Incompatibility reasons:**
  - /api/show thinking.values=[False, True] does not declare named 'low'
  - qwen3.5 renderer supports only boolean thinking [false, true]; HTTP 200 or boolean true does not confirm named 'low'
  - Orchestrator thinking-marker retention failed: first_rejection (missing=['T_REJ_1_FIRST_REJECTION_MARKER'], status=200); rejection_after_executed_pair (missing=['T_EXEC_1_EXECUTED_PAIR_MARKER', 'T_REJ_AFTER_EXEC_MARKER'], status=200); two_consecutive_rejections (missing=['T_TWO_REJ_1_MARKER', 'T_TWO_REJ_2_MARKER'], status=200); diagnostic_cleared_after_acceptance (missing=['T_TWO_REJ_1_MARKER', 'T_TWO_REJ_2_MARKER'], status=200); post_clarification_prompt (missing=['T_CLARIFY_DELEGATE_MARKER', 'T_CLARIFY_DELIVERED_ANSWER_MARKER'], status=200)

### Render & Token Calibration — Diagnostic-Only (`think=True`)

| Case | Render Exact Match | Local `input_tokens` | Server `prompt_eval_count` | `eval_count` | Client `elapsed_s` | Engine `total_s` | `/api/ps` VRAM / Total (GiB) |
|---|---|---:|---:|---:|---:|---:|---|
| `short` | `True` | 1000 | 1000 | 320 | 3.59 | 2.68 | 35.33 / 35.33 (ctx=65536) |
| `boundary_ok_57344` | `True` | 57344 | 57344 | 260 | 15.52 | 14.06 | 35.33 / 35.33 (ctx=65536) |
- **Overflow `57345`:** `passed=True`, `outcome={'type': 'NotSent', 'reason': 'context_overflow', 'input_tokens': 57345, 'attempts_sent': 0}`, `admission_requests=0`, `http_posts_sent=0`, `journal_preflight=True`, `graph_close_reason=internal_error`

### Journal & OTel Trace Linkage

- **SQLite event counts:** `{"model.finished": 2, "model.preflight": 1, "model.started": 2, "session.closed": 2, "session.opened": 2}`
- **Recorded live attempts:** `2`, with non-null `trace_id`: `2`

## Candidate: `qwen36-35b-a3b-r38` (`stackhand-qwen36-35b-a3b:q8-r38`)

- **Verdict:** `COMPATIBLE`
- **Run ID:** `i5-qwen36-35b-a3b-r38-1d804c68`
- **Ollama Version:** `0.40.21` (expected `0.40.21`)
- **Runtime Tag Digest:** `80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516`
- **Build Hash (`model_hash`):** `90b5ddc203f42c701a26e1eea398e7ecdf11736c34aef61e69e63a0dd8561296`
- **GGUF:** `Qwen3.6-35B-A3B-Q8_0.gguf` (36903139616 / 36903139616 bytes), expected SHA-256 `f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570`, SSH SHA-256 match=`True`, Ollama blob SHA-256 match=`True`
- **Modelfile:** `models/inference/qwen36-35b-a3b-r38.Modelfile` (SHA-256 `b0363f8d90213d1b4bebb6eb09b965ea244abc06036197c1edad1f46bf213319`)
- **Renderer / Parser:** `qwen3.8` / `qwen3.5` (`serving_context_length=65536`)

### Render & Token Calibration — Baseline (`think="low"`)

| Case | Render Exact Match | Local `input_tokens` | Server `prompt_eval_count` | `eval_count` | Client `elapsed_s` | Engine `total_s` | `/api/ps` VRAM / Total (GiB) |
|---|---|---:|---:|---:|---:|---:|---|
| `short` | `True` | 1026 | 1026 | 273 | 2.60 | 2.14 | 35.33 / 35.33 (ctx=65536) |
| `boundary_ok_57344` | `True` | 57344 | 57344 | 526 | 7.70 | 6.31 | 35.33 / 35.33 (ctx=65536) |
- **Overflow `57345`:** `passed=True`, `outcome={'type': 'NotSent', 'reason': 'context_overflow', 'input_tokens': 57345, 'attempts_sent': 0}`, `admission_requests=0`, `http_posts_sent=0`, `journal_preflight=True`, `graph_close_reason=internal_error`

### I10 Long-Context Verification

- **Catalog parity:** `passed=True` (`host`-only=17 tools, `host`+`web`=22 tools, `web.cert_expiry` web-only=`True`, `additionalProperties: false` preserved=`True`, zero `$ref`/`$defs`=`True`)

| Local Agent Stage (26 tools) | Local `input_tokens` | Server `prompt_eval_count` | `eval_count` | Client `elapsed_s` | Action | Valid |
|---|---:|---:|---:|---:|---|---|
| `first_turn` | 12811 | 12811 | 322 | 7.11 | `host.load_peaks` | `True` |
| `optional_window_log_errors` | 12829 | 12829 | 276 | 4.62 | `host.log_errors` | `True` |
| `mid_accumulation_10` | 33250 | 33250 | 85 | 7.92 | `web.cert_expiry` | `True` |
| `full_accumulation_20` | 53775 | 53775 | 407 | 15.73 | `None` | `False` |
| `overflow_guard` | 74193 | None | None | NULL | `context_overflow` | `True` |
- **I10 format/selection finding (`full_accumulation_20`):** action=`None`, raw `chosen_arguments=null`, first_problem=`call_count_zero`, reply_excerpt=`answer: По журналу измерений и мониторинга app-01 за период [2026-12-06T00:00:00Z, 2026-12-07T00:00:00Z) установлены следующие факты:  1. Пик загрузки CPU — 94,3 % в интервале с 18:10 до 18:20 UTC (ср`

- **Long add-server:** `passed=True`, `inspector_handoff_done=True`, `accepted_tags=['host', 'web', 'docker']`, `curator_remark_applied=True`, `curator_revised_card_ok=True`, curator isolation all passed=`True`

### Journal & OTel Trace Linkage

- **SQLite event counts:** `{"model.finished": 11, "model.preflight": 2, "model.started": 11, "session.closed": 2, "session.opened": 2, "tool.finished": 8, "tool.rejected": 1, "tool.started": 8}`
- **Recorded live attempts:** `11`, with non-null `trace_id`: `11`

<!-- I5_STAND_CHECK_SECTION_END -->

## Supplemental `RD-006` 5-Seed Turn 2 Reproducibility Probe (`stackhand-qwen36-35b-a3b:q8-r38`)

In addition to the persisted `seed=42` live run above (`i5-qwen36-35b-a3b-r38-1d804c68`, where `native_russian_local_agent` passed on warm `seed=42` while I10 `full_accumulation_20` failed with `first_problem_code=call_count_zero` by emitting plain prose `"answer: По журналу измерений..."`), an earlier cold-load `seed=42` run (`i5-qwen36-35b-a3b-r38-d8d126f1`) and a read-only 5-seed diagnostic (`seeds 42..46`, identical prompt and baseline parameters `temperature=1.0, top_p=0.95, top_k=20, think="low"`) showed:

- **Turn 1 (`host.now_resources`):** `5/5` valid native calls (`100%`).
- **Turn 2 (terminal `answer(text)` after `ToolMessage`):** `1/5` valid on the 5-seed probe (`seed=42` passed; `seeds 43, 44, 45, 46` all failed with `raw_tool_call_count=0` / `call_count_zero` by replying in plain Russian prose without invoking `answer`). Combined with the initial cold-load `seed=42` failure (`raw_tool_call_count=0`, `eval_count=215`), Turn 2 failed `5/6` times across Run 1 + 5-seed probe, and the same `call_count_zero` plain-prose failure mode recurred at 53,775 tokens in I10 `full_accumulation_20` (`i10.passed=False`).
- **Implication for CP4 (`I11 + E17 + ADR 008`):** `stackhand-qwen36-35b-a3b:q8-r38` satisfies all Ollama `0.40.21` protocol, renderer (`qwen3.8`), `think="low"`, orchestrator 5/5 thinking-retention, `57344`/`57345` calibration, and 100% VRAM @ 64k prerequisites (`i6_comparable_pair_ready=True`) at 4–10× lower latency than `stackhand-qwen38-27b:q8`, while exposing a systematic terminal-`answer` format-validity risk (`call_count_zero`) to be quantified across the 5-repeat canonical eval suite against the `>= 99%` tool-validity gate.

<!-- I11_LIVE_PATHS_SECTION -->

---

# Phase I-6 Part 2a (`I11`) Live Two-Path Baseline Measurement & Uniform Hardware GPU Occupancy

- **Executed (UTC):** `2026-12-10T08:47:01.086730Z` → `2026-12-10T09:10:18.942606Z` (`1397.856 s`)
- **Stand config:** `env=eval`, `batch=1`, `ollama_base_url=http://127.0.0.1:11434`, `gpu_measurement_source=nvidia_smi_l40_100ms`, `tariff=$0.50/h` (RD-003 (L40 48 GiB))
- **Read-only live stand hosts:** `web-01` (`10.0.1.11`, tags `host, web`) & `srv-1c` (`10.0.1.12`, tags `host, unsupported:1c, unsupported:db`), zero stand mutations.
- **Minimal prompt (5 repeats, seeds `[1001, 1002, 1003, 1004, 1005]`):** `Какая сейчас загрузка CPU и памяти на сервере web-01?`
- **Typical prompt (3 repeats, seeds `[2001, 2002, 2003]`):** `Сравни текущую загрузку CPU и памяти прямо сейчас на серверах web-01 и srv-1c и скажи, на каком сервере сейчас выше загрузка CPU.`
- **Warm-up policy:** 1 tiny unrecorded warm-up load (`keep_alive="30m"`, `num_ctx=65536`) per candidate switch (`model_preloaded_in_vram=True`); actual `load_duration` recorded on every attempt.
- **Artifact:** `models/inference/stand_reports/i11_live_paths.json` (verified via `assert_no_secrets`, zero raw public IPs).

## I11 Two-Candidate Side-by-Side Comparison

| Metric | `qwen38-27b` (`stackhand-qwen38-27b:q8`) | `qwen36-35b-a3b-r38` (`stackhand-qwen36-35b-a3b:q8-r38`) |
|---|---:|---:|
| Runtime Tag Digest (prefix) | `fc2c2411d9ff…` | `80ca873daa26…` |
| Build Hash (`model_hash`, prefix) | `9439e81db51c…` | `90b5ddc203f4…` |
| Minimal Path P50 / P95 (`<= 120 s` budget) | 60.14 s / 64.46 s (within=True) | 58.48 s / 68.95 s (within=True) |
| Minimal Canonical 4-Call Match | 5/5 | 1/5 |
| Typical Path P50 / P95 | 128.47 s / 138.23 s | 92.37 s / 112.13 s |
| Typical Canonical 5–7 Call Match | 2/3 | 0/3 |
| Per-Attempt P50 / P95 (`elapsed_ns`) | 8.32 s / 17.19 s | 3.92 s / 7.96 s |
| Logical Turns / Physical Attempts | 42 / 42 | 57 / 57 |
| `fmt-json` / `fmt-schema` / Tool Validity | 97.62% / 97.62% / 97.62% | 75.44% / 75.44% / 75.44% |
| Retry-Diagnostic Recovered Repeats | 1 | 7 |
| Measured Hardware GPU-Seconds (Total, 8 repeats) | 348.11 s | 127.20 s |
| Measured Hardware GPU Cost @ `$0.50/h` (RD-003) | $0.048349 | $0.017667 |
| Mean GPU-s & Cost / Minimal Repeat | 27.13 s ($0.003768) | 10.70 s ($0.001486) |
| Mean GPU-s & Cost / Typical Repeat | 70.83 s ($0.009837) | 24.57 s ($0.003412) |
| Ollama Engine Compute-s (separate, non-substitute) | 349.88 s (load=10.23 s) | 137.44 s (load=31.78 s) |
| Role Input Tokens P50 / Max (`orchestrator`) | 3392 / 3891 | 3550 / 4246 |
| Role Input Tokens P50 / Max (`local`) | 11088 / 11702 | 11076 / 12700 |
| U13 ↔ I11 SQLite Cross-Verification Parity | True | True |

## I11 Per-Repeat Ledger: `qwen38-27b` (`stackhand-qwen38-27b:q8`)

- **Warm-up:** `model_preloaded_in_vram=True`, `load_duration_s=0.002`, `ollama_ps={'name': 'stackhand-qwen38-27b:q8', 'digest': 'fc2c2411d9ff75b1c256321f77b6bbfd0a6048cb44fe19b2fba4d959d94d486b', 'size_bytes': 31912288583, 'size_vram_bytes': 31912288583, 'size_gib': 29.72, 'size_vram_gib': 29.72, 'full_vram_fit': True, 'context_length': 65536, 'expires_at': '2026-12-10T09:17:10.045439794Z'}`
- **Phoenix traces:** `query_ok=True`, indexed traces `31/31`, indexed spans `42/42`

| Path | Rep | Seed | Logical / Phys | Handles | Rejected | Retry Recov | Canon Match | E2E (s) | Session (s) | HW GPU (s) | Engine Compute (s) | Cost (USD) |
|---|---:|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---:|
| `minimal` | 1 | 1001 | 4 / 4 | 1 | 0 | `False` | `True` | 60.14 | 60.15 | 26.74 | 26.79 | $0.003714 |
| `minimal` | 2 | 1002 | 4 / 4 | 1 | 0 | `False` | `True` | 64.98 | 64.98 | 27.82 | 28.23 | $0.003864 |
| `minimal` | 3 | 1003 | 4 / 4 | 1 | 0 | `False` | `True` | 58.85 | 58.86 | 28.63 | 28.68 | $0.003977 |
| `minimal` | 4 | 1004 | 4 / 4 | 1 | 0 | `False` | `True` | 58.13 | 58.13 | 28.22 | 28.40 | $0.003919 |
| `minimal` | 5 | 1005 | 4 / 4 | 1 | 0 | `False` | `True` | 62.36 | 62.37 | 24.22 | 24.24 | $0.003363 |
| `typical` | 1 | 2001 | 8 / 8 | 2 | 1 | `True` | `False` | 128.47 | 128.47 | 67.11 | 67.87 | $0.009320 |
| `typical` | 2 | 2002 | 7 / 7 | 2 | 0 | `False` | `True` | 139.32 | 139.32 | 79.54 | 79.89 | $0.011047 |
| `typical` | 3 | 2003 | 7 / 7 | 2 | 0 | `False` | `True` | 128.02 | 128.03 | 65.83 | 65.79 | $0.009143 |

## I11 Per-Repeat Ledger: `qwen36-35b-a3b-r38` (`stackhand-qwen36-35b-a3b:q8-r38`)

- **Warm-up:** `model_preloaded_in_vram=True`, `load_duration_s=96.3734`, `ollama_ps={'name': 'stackhand-qwen36-35b-a3b:q8-r38', 'digest': '80ca873daa26fa4f20c6d93dfe39a5211de5ae52c4f0038a4045aa52ffa7e516', 'size_bytes': 37936022158, 'size_vram_bytes': 37936022158, 'size_gib': 35.33, 'size_vram_gib': 35.33, 'full_vram_fit': True, 'context_length': 65536, 'expires_at': '2026-12-10T09:30:36.131226935Z'}`
- **Phoenix traces:** `query_ok=True`, indexed traces `32/32`, indexed spans `57/57`

| Path | Rep | Seed | Logical / Phys | Handles | Rejected | Retry Recov | Canon Match | E2E (s) | Session (s) | HW GPU (s) | Engine Compute (s) | Cost (USD) |
|---|---:|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---:|
| `minimal` | 1 | 1001 | 5 / 5 | 1 | 1 | `True` | `False` | 62.11 | 62.12 | 15.18 | 16.02 | $0.002109 |
| `minimal` | 2 | 1002 | 5 / 5 | 1 | 1 | `True` | `False` | 58.48 | 58.48 | 10.62 | 11.89 | $0.001475 |
| `minimal` | 3 | 1003 | 5 / 5 | 1 | 1 | `True` | `False` | 51.21 | 51.22 | 7.63 | 8.71 | $0.001060 |
| `minimal` | 4 | 1004 | 7 / 7 | 2 | 2 | `True` | `False` | 70.66 | 70.67 | 12.10 | 12.57 | $0.001680 |
| `minimal` | 5 | 1005 | 4 / 4 | 1 | 0 | `False` | `True` | 43.24 | 43.25 | 7.97 | 8.96 | $0.001107 |
| `typical` | 1 | 2001 | 10 / 10 | 2 | 3 | `True` | `False` | 92.37 | 92.38 | 28.37 | 29.23 | $0.003940 |
| `typical` | 2 | 2002 | 9 / 9 | 2 | 2 | `True` | `False` | 85.38 | 85.38 | 17.85 | 19.88 | $0.002479 |
| `typical` | 3 | 2003 | 12 / 12 | 3 | 4 | `True` | `False` | 114.32 | 114.32 | 27.48 | 30.17 | $0.003817 |

<!-- I11_LIVE_PATHS_SECTION_END -->

<!-- I12_ADR008_SECTION -->

---

# Phase I-6 Part 2b (`I12`) Independent `E17 + I11` Reconciliation & Draft Joint ADR 008

- **Artifacts:** `models/inference/stand_reports/adr008_baseline_analysis.json` & `models/inference/stand_reports/adr008_baseline_analysis.md` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).
- **Reconciliation audit (Group I ↔ Group E):** `audit_passed=True` (`440/440` checks matched, `0` unexplained discrepancies; `1060/1060` exact `input_tokens == prompt_eval_count` parity).
- **Preliminary baseline recommendation (`recommended_with_tradeoff`, strict 5-repeat status `deferred`):** primary recommended build **`stackhand-qwen38-27b:q8`** (`digest=fc2c2411d9ff…`), leading on whole-leaf format validity (`94.8%` vs `82.6%` `fmt-json` / `81.8%` `fmt-schema`), clarifications & engineer questions, I10 20-handle long context, and I11 minimal `P95 <= 120 s`.
- **Explicit trade-off (`RD-006`):** **`stackhand-qwen36-35b-a3b:q8-r38`** (`digest=80ca873daa26…`) is 2.5–5.7× faster and cheaper on measured hardware GPU-seconds (`#1 add_server_e2e`: `70.30 s` vs `398.26 s`), while stock `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) remains excluded as incompatible with §4.4 & ADR 009.
- **§8.2 trigger & remaining work:** Both compatible builds fall below the `>= 99%` tool-call validity target on baseline prompts (empirically triggering single-variable §8.2 follow-up cycles), and finalizing 5-repeat ADR 008 requires completing remaining Repeat-1 27B units, Repeats 2–5 on both builds, manual spot-check of Repeat-1 judge verdicts, E18 blocking system tests, and author sign-off (`auto_rollback=False`, `run_order_sets_accepted_model=False`).

<!-- I12_ADR008_SECTION_END -->

<!-- I12_E19_A10_ADR008_SECTION -->

---

# Phase I-9 (`I12`) Independent `E19-A10` Closed 3/2/1 (`R1+R2+R3`, 490 obs) Reconciliation & Joint ADR 008

- **Artifacts:** `models/inference/stand_reports/adr008_e19_a10_analysis.json` & `models/inference/stand_reports/adr008_e19_a10_analysis.md` (verified via `assert_no_secrets`, zero raw public IPs, zero personal filesystem paths).
- **Reconciliation audit (Group I ↔ Group E):** `audit_passed=True` (`739/739` checks matched across both `summary.json`, `adr008-evidence.json`, and `kt4-budgets.json` [`3220` live calls], `0` unexplained discrepancies; `3216/3216` exact `ok`-send `input_tokens == prompt_eval_count` parity over `3220` sends, `0` mismatches).
- **Closed 3/2/1 scope & Invariant 6 GPU honesty:** `qwen38-27b` closed at `489/489` planned (`R1=215`, `R2=199` planned + `1` extra append-only `init/e2e/1c-site/02-confirm-record-probes[default]` = `200`, `R3=75` -> `490` append-only, `pending_judge_units=0`); `qwen36-35b-a3b-r38` `215/215` R1 only (per user decision not to run 35B R2/R3); `5/5` stands verified clean `Stand I` (`runs/e19-a10-stand-cleanup-audit.json`). Hardware GPU (`nvidia_smi_l40_100ms` @ `$0.50/h` RD-003): `qwen38-27b` R1+R2+R3 `2222/2224` (`coverage_complete=False`, `total_cost_usd=None`, known `45050.99 s` / `12.5142 h` / `>= $6.257082`; R1 `986/988` known `20150.82 s`; R2 `734/734` complete `14779.37 s` / `$2.052690`; R3 `502/502` complete `10120.80 s` / `$1.405667`), `qwen36-35b-a3b-r38` R1 `996/996` complete (`5173.80 s` / `$0.718584`).
- **Group I ADR 008 recommendation (`recommended_with_tradeoff`, `final_adr008_status=closed_3_2_1_pending_author_signoff`, `author_decision_ownership=pending_authors`):** **`stackhand-qwen38-27b:q8`** (`digest=fc2c2411d9ff…`) leads quality across paired R1 RB (`86/111` vs `84/111`), Judge (`23/105` vs `14/105`), E2E (`6/36` vs `4/36` paired (`4/37` full)), and Chains (R1 `3/8` vs `0/8`; 27B R2 `4/8`, R3 `0/8`, total `7/24`).
- **Explicit trade-off (`RD-006`):** **`stackhand-qwen36-35b-a3b:q8-r38`** (`digest=80ca873daa26…`) is ~`3.89×` faster and cheaper on full R1 measured HW GPU (`#1 add_server_e2e`: `62.81 s` vs `323.89 s`), while stock `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) stays excluded (`previous_accepted_build=None`, `auto_rollback=False`, `run_order_sets_accepted_model=False`).

<!-- I12_E19_A10_ADR008_SECTION_END -->

<!-- O02_T09_LIVE_TTFT_SECTION -->

---

# Wave `I-12` (`O-02-T09`) Live 4-Role TTFT Verification on Patched Ollama `0.40.21` & Phoenix `22.3.0`

- **Artifacts:** `models/inference/stand_reports/o02_t09_live_ttft_report.json` & `models/inference/stand_reports/o02_t09_live_ttft_report.md` (verified via `assert_artifact_clean`: zero raw private text, zero public IPs, zero personal paths, zero secrets).
- **Executed (UTC):** `2026-12-18T21:34:57.494887Z` → `2026-12-18T21:38:44.017124Z` (`226.522 s`), **`overall_passed=True`**.
- **Stand identity & VRAM:** Ollama `0.40.21`, tag `stackhand-qwen38-27b:q8` (digest `fc2c2411d9ff…`), 100% GPU VRAM fit (`29.72/29.72` GiB, `cpu_offload_bytes=0`, `context_length=65536`), Arize Phoenix `22.3.0` (`healthy=True`).
- **4-role parity & TTFT (`4/4` passed):** 100% byte-identical `request_body_sha256` (Control vs Instrumented), `0` leaked `X-Stackhand-*` headers on Control, `0`-token drift (`local_input_tokens == prompt_eval_count`), real `linux_clock_monotonic` TTFT (`ollama_0.40.21_llamacpp_b12973_v1`) distinct from `prompt_eval_duration` & `total_duration`, SQLite `JournalStore` round-trip (`model.started`/`model.finished` + `raw_ollama_tool_calls_json`), and Phoenix span indexing (`4/4`).

| Role | Tokens (`local == srv`) | `ttft_ms` | `prompt_eval_ms` | `elapsed_ms` | `body_sha256` Match | Tool Arg Types | Phoenix Indexed | Passed |
|---|---:|---:|---:|---:|---|---|---|---|
| `orchestrator` | `2881 == 2881` | `257.766` | `238.653` | `18246.930` | `True` | `delegate(server-name:str, prompt:str)` | `True` | **`True`** |
| `local_agent` | `7317 == 7317` | `221.903` | `199.692` | `11320.977` | `True` | `host.load_peaks(resource:str, threshold_pct:int, window:dict)` | `True` | **`True`** |
| `inspector` | `3138 == 3138` | `204.156` | `191.631` | `13764.554` | `True` | `insp.hardware(dict); insp.os_packages(dict); insp.services_processes(dict); insp.ports(dict); insp.volumes(dict); insp.scheduler(dict); insp.backup_jobs(dict); insp.path_check(path:str); insp.account_rights(dict)` | `True` | **`True`** |
| `curator` | `1929 == 1929` | `201.085` | `190.507` | `20017.271` | `True` | `QA(question:str)` | `True` | **`True`** |

- **Live-intercepted fault injection (`4/4` passed on real live HTTP 200 responses):** `fault_missing_first_token_mark`→`missing_first_token_mark` (pass=`True`), `fault_missing_start_mark`→`missing_start_mark` (pass=`True`), `fault_mismatched_attempt_id`→`attempt_id_mismatch` (pass=`True`), `fault_incompatible_clock`→`incompatible_clock` (pass=`True`) — all recorded `ttft_ns=None`, preserved real engine durations without substitution, and persisted cleanly in SQLite `JournalStore`.

<!-- O02_T09_LIVE_TTFT_SECTION_END -->

<!-- O06_27B_RECONCILIATION_SECTION -->

---

# Wave `I-15` (`I12`) Independent Reconciliation of Live `489/489` `O-06` Leader Run (`o06-qwen38-27b`)

- **Artifacts:** `models/inference/stand_reports/o06_27b_reconciliation.json` & `models/inference/stand_reports/o06_27b_reconciliation.md` (verified via `assert_artifact_clean`: zero public IPv4s, zero personal paths, zero secrets).
- **Cross-audit verdict (`observations.jsonl` ↔ `summary.json`, 10 sections):** **`audit_passed=True`** (`2801/2801` checks matched, **`0`** unexplained discrepancies, `4` documented definitional notes).
- **Strict `06.2` manifest & single-digest integrity:** `repeat_schedule=3-2-1` (`hash_valid=True`, `R1=215, R2=199, R3=75` -> `489/489`, `extra=0`, `pending_judge=0`, `coverage_status=complete`), single digest `fc2c2411d9ff…` (`series_valid=True`, `violations=0`, `fixture_sends=0`), Ollama `0.40.21`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, `num_ctx=65536`, `num_predict=8192`, `think="low"`, `stream=False`.
- **Physical sends & token parity:** `2,158` sends (`ok=2,156`, `timeout=2`, `preflight_not_sent=0`, `unterminated=0`), `confirmed_input_tokens=21,761,545`, `confirmed_output_tokens=858,435` (`2156/2158`, honest `total_*_tokens=None`), **`2156/2156`** exact `local input_tokens == server prompt_eval_count` (`0` mismatches).
- **Live server TTFT (`2156/2158`, R-7) & `O-02-T09` parity:** `min=170.476 ms`, `P50=1,794.293 ms`, `P95=11,365.251 ms`, `max=83,237.850 ms`; all `2156` measured sends satisfy `ttft_ns == first - start`, `0 <= ttft_ns <= elapsed_ns`, `!= prompt_eval_duration`, `!= total_duration`, `linux_clock_monotonic`, `ollama_0.40.21_llamacpp_b12973_v1`; `2` timeouts have `ttft_ns=None` (`attempt_failed_timeout`, zero substitution); `O-02-T09` parity=`True`.
- **Hardware GPU & Invariant 6 honesty (`$0.50/h` RD-003):** attempt-level (`2158/2158`, `nvidia_smi_l40_100ms`) = **`42,191.41 s`** (`11.7198 h`, **`$5.86`**); unit-level (`488/489`) honestly keeps `total_cost_usd=None` (`known_cost_usd=$5.859918` lower bound) due to `chain/03` R1 runtime `TimeoutError` (`session:err-210`, `gpu_seconds=None`).
- **Format validity (`fmt-json` / `fmt-schema`):** confirmed `2008/2156` (`93.14%`) / `2004/2156` (`92.95%`), honest `value=None` due to incomplete scope `session:err-210` (both below `99%` §3.1 target and `97%` alert).

<!-- O06_27B_RECONCILIATION_SECTION_END -->

<!-- O06_27B_HOLDOUT_RECONCILIATION_SECTION -->

---

# Wave `I-16` (`I12`) Independent Closed-Holdout Reconciliation of Completed `24/24` `O-06` Run (`o06-holdout-qwen38-27b`)

- **Artifacts:** `models/inference/stand_reports/o06_27b_holdout_reconciliation.json` & `models/inference/stand_reports/o06_27b_holdout_reconciliation.md` (verified via `assert_artifact_clean` + `assert_closed_holdout_report_sanitized`: zero holdout prompts, user messages, rubrics, verdict prose, raw tool arguments, public IPv4s, personal paths, or secrets).
- **Cross-audit verdict (`observations.jsonl` ↔ `summary.json`, 13 sections):** **`audit_passed=True`** (`529/529` checks matched, **`0`** unexplained discrepancies, `0` documented definitional notes).
- **Strict `06.2` manifest & single-digest integrity:** `split=closed_holdout`, `repeat_schedule_version=holdout-e2e-v1`, `repeat_schedule_hash=a0acde84…`, `repeat_schedule=3-2-1` (`hash_valid=True`, `R1=8, R2=8, R3=8` -> `24/24`, `extra=0`, `pending_judge=0`, `coverage_status=complete`), single digest `fc2c2411d9ff…` (`series_valid=True`, `violations=0`, `fixture_sends=0`), Ollama `0.40.21`, `temperature=1.0`, `top_p=0.95`, `top_k=20`, `num_ctx=65536`, `num_predict=8192`, `think="low"`, `stream=False`.
- **Physical sends & token parity:** `219` sends (`ok=219`, `timeout=0`, `preflight_not_sent=0`, `unterminated=0`), `confirmed_input_tokens=2,101,032`, `confirmed_output_tokens=106,215` (`219/219`, complete `total_input_tokens=2,101,032` / `total_output_tokens=106,215`), **`219/219`** exact `local input_tokens == server prompt_eval_count` (`0` mismatches).
- **Live server TTFT (`219/219`, R-7) & `O-02-T09` parity:** `min=555.574 ms`, `P50=2,152.735 ms`, `P95=11,661.245 ms`, `max=15,911.049 ms`; all `219` measured sends satisfy `ttft_ns == first - start`, `0 <= ttft_ns <= elapsed_ns`, `!= prompt_eval_duration`, `!= total_duration`, `linux_clock_monotonic`, `ollama_0.40.21_llamacpp_b12973_v1`; 100% coverage (`0` missing/unmeasured sends, `0` engine-duration substitutions); `O-02-T09` parity=`True`.
- **Hardware GPU & Invariant 6 honesty (`$0.50/h` RD-003):** attempt-level (`219/219`, `nvidia_smi_l40_100ms`) = **`5,175.22 s`** (`1.4376 h`, **`$0.72`**); unit-level (`24/24`, `coverage_complete=True`) matches identically: **`5,175.22 s`** (`1.4376 h`, **`$0.72`**).
- **Format validity (`fmt-json` / `fmt-schema`) & E2E parity:** confirmed `197/219` (`89.95%`) / `197/219` (`89.95%`), complete non-None `value` (`89.95%` / `89.95%`; both below `99%` §3.1 target and `97%` alert). Holdout E2E: `e2e-expected-state=15/24` (`62.50%`), `e2e=0/24` (`0.00%`).

<!-- O06_27B_HOLDOUT_RECONCILIATION_SECTION_END -->

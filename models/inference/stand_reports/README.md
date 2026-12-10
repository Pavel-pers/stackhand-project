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

## Supplemental `RD-006` 5-Seed Turn 2 Reproducibility Probe (`stackhand-qwen36-35b-a3b:q8-r38`)

In addition to the persisted `seed=42` live run above (`i5-qwen36-35b-a3b-r38-1d804c68`, where `native_russian_local_agent` passed on warm `seed=42` while I10 `full_accumulation_20` failed with `first_problem_code=call_count_zero` by emitting plain prose `"answer: По журналу измерений..."`), an earlier cold-load `seed=42` run (`i5-qwen36-35b-a3b-r38-d8d126f1`) and a read-only 5-seed diagnostic (`seeds 42..46`, identical prompt and baseline parameters `temperature=1.0, top_p=0.95, top_k=20, think="low"`) showed:

- **Turn 1 (`host.now_resources`):** `5/5` valid native calls (`100%`).
- **Turn 2 (terminal `answer(text)` after `ToolMessage`):** `1/5` valid on the 5-seed probe (`seed=42` passed; `seeds 43, 44, 45, 46` all failed with `raw_tool_call_count=0` / `call_count_zero` by replying in plain Russian prose without invoking `answer`). Combined with the initial cold-load `seed=42` failure (`raw_tool_call_count=0`, `eval_count=215`), Turn 2 failed `5/6` times across Run 1 + 5-seed probe, and the same `call_count_zero` plain-prose failure mode recurred at 53,775 tokens in I10 `full_accumulation_20` (`i10.passed=False`).
- **Implication for CP4 (`I11 + E17 + ADR 008`):** `stackhand-qwen36-35b-a3b:q8-r38` satisfies all Ollama `0.40.21` protocol, renderer (`qwen3.8`), `think="low"`, orchestrator 5/5 thinking-retention, `57344`/`57345` calibration, and 100% VRAM @ 64k prerequisites (`i6_comparable_pair_ready=True`) at 4–10× lower latency than `stackhand-qwen38-27b:q8`, while exposing a systematic terminal-`answer` format-validity risk (`call_count_zero`) to be quantified across the 5-repeat canonical eval suite against the `>= 99%` tool-validity gate.

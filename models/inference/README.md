# Reproducible Ollama Baseline Builds (`0.40.21`) — Group I (`I04` / `I05`)

Two Q8_0 candidate builds for Stackhand (§4.4 of Design v0.4, `docs/canon/design/ollama-baseline.md`).
All four Stackhand roles (orchestrator, local agent, inspector, curator) share a single active build
and single active generation (`batch=1`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_MAX_LOADED_MODELS=1`).

## Candidate Provenance

| Candidate | Ollama Tag | GGUF Revision (`ggml-org`) | GGUF Size (bytes) | Expected GGUF SHA-256 | Modelfile | Renderer / Parser | Status |
|---|---|---|---:|---|---|---|---|
| `qwen38-27b` (`Qwen3.8-27B`) | `stackhand-qwen38-27b:q8` | `04022f64f79dd60cc01a1916a0021683f6bf5a06` (`04022f6`) | `28595758336` | `33adc1230e22c8b7acfc075e4fdb0f115ce3d396c1494f7b623dea4d672660d7` | `qwen38-27b.Modelfile` | `qwen3.8` / `qwen3.5` | Baseline candidate |
| `qwen36-35b-a3b` (`Qwen3.6-35B-A3B`) | `stackhand-qwen36-35b-a3b:q8` | `eb0b3cc97fecddab7eee6e6ffdbe92d2a00afcea` (`eb0b3cc`) | `36903139616` | `f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570` | `qwen36-35b-a3b.Modelfile` | `qwen3.5` / `qwen3.5` | Documented incompatible under stock `RENDERER qwen3.5` (preserved untouched) |
| `qwen36-35b-a3b-r38` (`Qwen3.6-35B-A3B`, `RD-006`) | `stackhand-qwen36-35b-a3b:q8-r38` | `eb0b3cc97fecddab7eee6e6ffdbe92d2a00afcea` (`eb0b3cc`) | `36903139616` | `f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570` | `qwen36-35b-a3b-r38.Modelfile` | `qwen3.8` / `qwen3.5` | Controlled single-variable `RD-006` cycle (`RENDERER qwen3.5 -> qwen3.8`) |

### Controlled Single-Variable `RD-006` Cycle (`qwen36-35b-a3b-r38.Modelfile`)
Per `docs/canon/design/ollama-baseline.md` (§«Изменение конфигурации», «Один цикл проверяет одно изменение»):
- Original `qwen36-35b-a3b.Modelfile` (`stackhand-qwen36-35b-a3b:q8`) is preserved verbatim as documented **INCOMPATIBLE** under stock `RENDERER qwen3.5` (`thinking.values=[false, true]`, no named `think="low"`, drops prior assistant `<think>` blocks across user/diagnostic turns).
- `qwen36-35b-a3b-r38.Modelfile` (`stackhand-qwen36-35b-a3b:q8-r38`) changes **only** `RENDERER qwen3.5` → `RENDERER qwen3.8` while keeping the exact same verified GGUF weights (`f189cedbe18dc524dd74014b23431081262bc9fcc57c18fec7a7a25149246570`), `PARSER qwen3.5`, tokenizer metadata (`qwen36-35b-a3b-gguf-meta.json.gz`), and baseline generation parameters (`num_ctx=65536`, `num_predict=8192`, `temperature=1.0`, `top_p=0.95`, `top_k=20`).
- **Live L40 `RD-006` Empirical Outcome (`models/inference/stand_reports/qwen36-35b-a3b-r38.json`):**
  - **Protocol / Renderer / Calibration / VRAM @ 64k:** ALL PASSED (`thinking.values=[false, "low", "medium", "xhigh"]`, `QWEN38_LOW_REASONING_INSTRUCTIONS` present, orchestrator 5/5 thinking-marker retention with 0-char diff, `short` `1026==1026` in `2.60s`, `57344==57344` in `7.70s` warm, `57345` local preflight refusal with 0 POSTs, 100% VRAM fit `35.33/35.33 GiB` @ 64k, `13/13` spans indexed in Arize Phoenix).
  - **Tool-Calling & Terminal `answer(text)` Format Finding (`call_count_zero`):** All read/inspector/curator tool calls (`host.now_resources`, `host.load_peaks` + `window` dict, `host.log_errors` + optional `anyOf` `window` dict, `web.cert_expiry`, `submit`, `confirmation` #1 & #2) passed at 4–10× lower latency than `qwen38-27b`. However, on terminal `answer(text)` after tool results, `stackhand-qwen36-35b-a3b:q8-r38` repeatedly emitted plain Russian prose (`raw_tool_call_count=0`, `first_problem_code="call_count_zero"`):
    - I10 `full_accumulation_20` (53,775 tokens): **FAIL** (`i10.passed=False`) — emitted `"answer: По журналу измерений..."` as plain text instead of `<tool_call><function=answer>`.
    - I09 Step 4 Turn 2 reproducibility probe (`seeds 42..46`, `temperature=1.0`): Turn 1 (`host.now_resources`) passed `5/5`, while Turn 2 (`answer`) passed only `1/5` (`seed=42` passed on warm repeat & Run 2; initial Run 1 `seed=42` and `seeds 43, 44, 45, 46` all failed with `call_count_zero` plain prose — `5/6` failures across Run 1 + 5-seed probe).
  - Live L40 compatibility & calibration results for all three tags are persisted in `models/inference/stand_reports/`.

### Baseline Parameters (Both Candidates)
- Engine version: Ollama `0.40.21`
- Context window: `num_ctx = 65536`
- Output reserve (including thinking): `num_predict = 8192` → max allowed input = `57344` tokens (`57345` stops locally with `context_overflow`, 0 POSTs)
- Sampling: `temperature = 1.0`, `top_p = 0.95`, `top_k = 20`
- Per-request fields: `stream = false`, `truncate = false`, `think = "low"`, per-run `seed`

### Distinct Identity Digests
Build provenance in `stackhand.inference.profiles.BuildProfile.manifest_identity()` keeps four identities strictly separate:
1. **`expected_gguf_sha256`**: SHA-256 of the verified GGUF weights file (`models/inference/SHA256SUMS`).
2. **`modelfile_sha256`**: SHA-256 computed from the tracked `models/inference/*.Modelfile`.
3. **`expected_metadata_gz_sha256` / `expected_metadata_json_sha256`**: SHA-256 of the GGUF tokenizer header metadata extracted directly from the verified GGUF files (`models/inference/metadata/*-gguf-meta.json.gz`, verified before loading the tokenizer).
4. **`runtime_tag_digest`**: Digest of the installed Ollama tag from `/api/tags` — always `None` locally in Phase I-2 and populated only from live Ollama in Phase I-5. Two digests under the same tag name identify distinct builds.

### Renderer Differences in Ollama `0.40.21` (`models/inference/metadata/ollama_v0.40.21_qwen35.go`)
- **`qwen3.8` (`Qwen3.8-27B`)**:
  - Declares `thinking.values = [false, "low", "medium", "xhigh"]` (default `"xhigh"`).
  - Injects low-effort guidance into the leading `system` turn when `think="low"`.
  - Sets `alwaysRenderAssistantThinkBlock = true`: preserves prior assistant `thinking` across user clarifications.
  - Folds `system`/`developer` turns into a single leading `system` turn and rejects transcripts without a non-tool-response user query.
- **`qwen3.5` (`Qwen3.6-35B-A3B`)**:
  - Declares `thinking.values = [false, true]` (default `true`); does **not** inject `qwen3.8` reasoning-effort guidance.
  - Sets `alwaysRenderAssistantThinkBlock = false`: renders prior assistant `<think>` blocks only *after* the last user query (`i > lastQueryIndex`), dropping earlier thinking after a user clarification.
  - Phase I-5 stand checks (`docs/plans/I/I-5-stand.md`) verify actual `/api/show` `thinking.values` and thinking retention on live Ollama `0.40.21` before allowing comparable baseline runs.

## Local Path Convention & Metadata Verification (CPU-Only, Zero Network)

Tracked GGUF tokenizer headers and Ollama `0.40.21` renderer sources live in `models/inference/metadata/`.
Verify tracked metadata checksums from the repository root:

```sh
shasum -a 256 -c models/inference/metadata/SHA256SUMS
```

Run Phase I-1 & I-2 deterministic CPU-only checks (zero network/Ollama requests):

```sh
LANGSMITH_TRACING=false .venv/bin/pytest -v pytests/inference
```

## Creating Tags on the GPU Stand (Phase I-5)

All three Modelfiles point `FROM` to `/mnt/storage/gguf/<GGUF_FILENAME>`, matching the verified GGUF storage directory on the L40 stand.
If weights are stored in a different local directory, mirror `/mnt/storage/gguf` via symlink or bind mount so tracked Modelfile hashes stay identical.

```sh
set -eu
# 1. Verify Ollama version is 0.40.21
test "$(curl -fsS http://127.0.0.1:11434/api/version | python3 -c 'import sys,json; print(json.load(sys.stdin)["version"])')" = "0.40.21"

# 2. Verify GGUF weight SHA-256 digests on the GPU host
(cd /mnt/storage/gguf && sha256sum --check --strict /path/to/repo/models/inference/SHA256SUMS)

# 3. Create reproducible tags (one active model at a time, OLLAMA_NUM_PARALLEL=1, OLLAMA_MAX_LOADED_MODELS=1)
ollama create stackhand-qwen38-27b:q8 -f models/inference/qwen38-27b.Modelfile
ollama create stackhand-qwen36-35b-a3b:q8 -f models/inference/qwen36-35b-a3b.Modelfile
ollama create stackhand-qwen36-35b-a3b:q8-r38 -f models/inference/qwen36-35b-a3b-r38.Modelfile

# 4. Record runtime tag digests & /api/show outputs in Phase I-5 stand protocol
ollama show --modelfile stackhand-qwen38-27b:q8
ollama show --modelfile stackhand-qwen36-35b-a3b:q8
ollama show --modelfile stackhand-qwen36-35b-a3b:q8-r38
```

Q6_K for `Qwen3.6-35B-A3B` is out of scope unless Q8_0 hits measured VRAM limits on 48 GiB GPU, and would require a separate versioned cycle and recalibration.

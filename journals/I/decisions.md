# Group I (Inference & Ollama Baseline) — Decisions Log

## Inherited Canon & Root Decisions
- **Canon (2026-12-09, reviewed):** `docs/canon/architecture/inference.md`, `docs/canon/contracts/inference-client.md`, `docs/canon/design/ollama-baseline.md`.
- **Archive prototype note (2026-12-08):** `docs/sources/attachments/I/stackhand-group-i.patch` documented 4 loss modes in `langchain-ollama==1.2.0` / `langchain-core==1.9.2` / `ollama==0.6.5` / `httpx==0.28.1`. Note: current canon strictly retries ONLY `network` once (I-3) and treats `timeout`, `http`, `protocol` as terminal `Failure`s.
- **Root RD-003:** GPU hourly rate fixed at `$0.50/hour` (L40 48 GiB VRAM) for I11/E16 cost reporting.
- **Root RD-004:** Group I owns `stackhand/inference/`, `models/inference/`, `pytests/inference/`.

## Group I Implementation Decisions

### ID-001 · Phase I-1 Public API, Boundary Fixes & Local ID Origin (`2026-12-10`)
- **Modules:** `stackhand/inference/types.py`, `stackhand/inference/codec.py`, `stackhand/inference/client.py`, re-exported via `stackhand/inference/__init__.py`.
- **Exported Contract Types (aligned with Group A `A-01`):**
  - `ModelInput(messages: Sequence[BaseMessage], tools: Sequence[dict[str, Any]] = ())` — frozen dataclass accepting both `list` and `tuple`, storing immutable `tuple` internally.
  - `ModelConfig(model, seed, think="low", num_ctx=65536, num_predict=8192, temperature=1.0, top_p=0.95, top_k=20, truncate=False)` — frozen; separate from `ModelInput`.
  - `PreparedRequest(payload: dict[str, Any], body: bytes, model: str, seed: int)` — frozen canonical JSON payload + UTF-8 serialized wire bytes, produced by pure `prepare_request(request, config)` so I-2 renders/counts and I-1/I-3 transmits the exact same bytes.
  - `Reply(message: AIMessage, elapsed_ns: int)`, `Failure(kind: Literal["network", "timeout", "http", "protocol"], detail: str, elapsed_ns: int, status: int | None = None)`, `NotSent(reason: Literal["context_overflow", "model_call_limit"], input_tokens: int | None, attempts_sent: int)`.
  - `EngineMetrics(prompt_eval_count, eval_count, total_duration, load_duration, prompt_eval_duration, eval_duration)` + `extract_engine_metrics(message)`.
  - `RequestPreparationError(InferencePreflightError)` with `.step = "prepare"` raised prior to admission/POST on local preparation errors.
  - `AttemptClient` protocol + `OllamaAttempt` single-attempt async adapter (`asyncio.Lock` enforcing `batch=1`, `asyncio.timeout(timeout_s)` total deadline, `follow_redirects=False`, `trust_env=False`, `httpx.AsyncHTTPTransport(retries=0, trust_env=False)`).
- **Verified Pinned SDK Losses & Minimal Boundary Fixes (`langchain-core==1.9.2`, `langchain-ollama==1.2.0`, `ollama==0.6.5`, `httpx==0.28.1`):**
  1. `langchain_ollama._get_tool_calls_from_response` overwrote native call IDs with `uuid4()`; `ollama._types.Message` dropped call IDs on outbound re-serialization.
  2. `_parse_arguments_from_tool_call` coerced string `'["cpu"]'` into `list` and raised `OutputParserException` on malformed args.
  3. `ChatOllama._convert_messages_to_ollama_messages` omitted `tool_name` on `ToolMessage`.
  4. `ollama._types.Tool` Pydantic models stripped nested `additionalProperties: false`.
  5. `ollama._client.BaseClient` defaulted to `follow_redirects=True`.
- **Local ID Origin Convention:** Client-generated local IDs recorded in `AIMessage.additional_kwargs["ollama_local_tool_call_ids"]` (`{local_id: raw_index}`), stripped from outgoing wire `tool_calls` and matching `ToolMessage.tool_call_id` while preserving genuine engine-issued native IDs, pair order, and `tool_name`.
- **Partial Usage Convention:** Raw counters & durations live in `response_metadata` (missing -> `None`). `AIMessage.usage_metadata` is populated ONLY when BOTH `prompt_eval_count` and `eval_count` are strict non-negative `int`s.

### ID-002 · Phase I-2 Modelfiles, Exact Ollama `v0.40.21` Renderers, Verified GGUF Tokenizer & Budget Gate (`2026-12-10`)
- **Model Artifacts (`models/inference/`):**
  - `qwen38-27b.Modelfile` (SHA-256 `e2ef4ba0d86d59c831cc080254895f28afb24fe65feaea4ade7c9fae9e87445f`): `FROM /mnt/storage/gguf/Qwen3.8-27B-Q8_0.gguf`, `RENDERER qwen3.8`, `PARSER qwen3.5`, `num_ctx 65536`, `num_predict 8192`, `temperature 1.0`, `top_p 0.95`, `top_k 20`.
  - `qwen36-35b-a3b.Modelfile` (SHA-256 `8318bf98a1a9617d3edb5937f34c5be02653838113688922cc324b76360f3252`): `FROM /mnt/storage/gguf/Qwen3.6-35B-A3B-Q8_0.gguf`, `RENDERER qwen3.5`, `PARSER qwen3.5`, same baseline parameters.
  - `models/inference/SHA256SUMS` (pinned upstream GGUF hashes), cleanly regenerated `models/inference/metadata/SHA256SUMS` (`shasum -a 256 -c` verified), and `models/inference/README.md`.
- **Renderer Findings (`models/inference/metadata/ollama_v0.40.21_qwen35.go`):**
  - Both GGUFs share identical tokenizer tables (`248,320` vocab, `247,587` merges, `gpt2` + `qwen35` pre-tokenizer + NFC normalizer, `27` CONTROL + `6` USER_DEFINED special tokens, `243` UNUSED `[PAD...]` slots), verified 100% token-ID-for-token-ID between Rust `tokenizers` and an independent stdlib pure-Python GGUF BPE encoder.
  - `qwen3.8` (`Qwen3.8-27B`) supports named `think="low"` (injecting `QWEN38_LOW_REASONING_INSTRUCTIONS`, +26 tokens) and `alwaysRenderAssistantThinkBlock=True` (retains prior thinking even before the latest user clarification).
  - `qwen3.5` (`Qwen3.6-35B-A3B`) advertises boolean-only `Thinking().Values=(False, True)` without `qwen3.8` reasoning-effort guidance, and `alwaysRenderAssistantThinkBlock=False` (drops earlier thinking before `lastQueryIndex` after a new user clarification). Live server behavior on both installed tags will be formally recorded in Phase I-5 per `ollama-baseline.md`.
- **Exported Interfaces (`stackhand/inference/{profiles,renderer,tokenizer,context}.py`, re-exported from `stackhand.inference`):**
  - Preflight exceptions: `InferencePreflightError(ValueError)` (`.step`, `.input_tokens=None`) with subclasses `RequestPreparationError("prepare")`, `RequestRenderError("render")`, `TokenizationError("tokenize")`.
  - Profiles: `BuildProfile`, `QWEN38_27B_PROFILE`, `QWEN36_35B_A3B_PROFILE`, `BUILD_PROFILES`, `get_build_profile`, `parse_modelfile`, `sha256_bytes`, `sha256_file` — strictly distinguishing `expected_gguf_sha256`, `modelfile_sha256()`, metadata gz/json SHA-256s, and `runtime_tag_digest: str | None = None`.
  - Renderer: `Qwen35Renderer`, `new_qwen38_renderer`, `new_qwen35_renderer`, `get_renderer`, `render_prepared_request`.
  - Tokenizer & H02 Counter: `VerifiedGGUFTokenizer`, `load_verified_gguf_metadata`, `load_tokenizer`, `load_text_token_counter(profile) -> Callable[[str], int]` (directly verified with `stackhand.handles.Observation.bounded`), `clear_tokenizer_cache`. Both `.json.gz` and uncompressed JSON SHA-256s are checked prior to loading with zero fallback on mismatch.
  - Budget Gate & I-5 Calibration: `ContextBudgetGate`, `ContextBudgetResult`, `check_context_budget`, `ControlInputCase`, `build_short_control_input`, `build_exact_token_control_input`, `build_calibration_cases`.

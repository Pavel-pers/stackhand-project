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
  - `RequestPreparationError(ValueError)` with `.step = "prepare"` raised prior to admission/POST on local preparation errors.
  - `AttemptClient` protocol + `OllamaAttempt` single-attempt async adapter (`asyncio.Lock` enforcing `batch=1`, `asyncio.timeout(timeout_s)` total deadline, `follow_redirects=False`, `trust_env=False`, `httpx.AsyncHTTPTransport(retries=0, trust_env=False)`).
- **Verified Pinned SDK Losses & Minimal Boundary Fixes (`langchain-core==1.9.2`, `langchain-ollama==1.2.0`, `ollama==0.6.5`, `httpx==0.28.1`):**
  1. `langchain_ollama._get_tool_calls_from_response` overwrote native call IDs with `uuid4()`; `ollama._types.Message` dropped call IDs on outbound re-serialization.
  2. `_parse_arguments_from_tool_call` coerced string `'["cpu"]'` into `list` and raised `OutputParserException` on malformed args.
  3. `ChatOllama._convert_messages_to_ollama_messages` omitted `tool_name` on `ToolMessage`.
  4. `ollama._types.Tool` Pydantic models stripped nested `additionalProperties: false`.
  5. `ollama._client.BaseClient` defaulted to `follow_redirects=True`.
  - **Fix:** Retain `ChatOllama.bind_tools` + `ChatOllama._chat_params(..., stream=False, truncate=config.truncate)`, patch only `AIMessage` raw tool calls / `ToolMessage` `tool_name` & ID origin at the JSON boundary, transmit canonical `PreparedRequest.body` via `_async_client._request_raw("POST", "/api/chat", ...)` with redirects/retries disabled, and decode raw JSON directly into `AIMessage` with `additional_kwargs["ollama_tool_calls"]`, `additional_kwargs["reasoning_content"]`, and `additional_kwargs["ollama_local_tool_call_ids"]`.
- **Local ID Origin Convention:** When Ollama omits `id`, the client assigns one local ID and records `{local_id: raw_index}` in `AIMessage.additional_kwargs["ollama_local_tool_call_ids"]` (helpers: `local_tool_call_ids(msg)`, `is_local_tool_call_id(msg, call_id)`). Outgoing wire POSTs omit `id` on those assistant tool calls and omit `tool_call_id` on matching `ToolMessage`s while preserving genuine engine-issued native IDs, pair order, and `tool_name`.
- **Partial Usage Convention:** Raw `prompt_eval_count`, `eval_count`, and engine durations live in `response_metadata` (missing -> `None`). `AIMessage.usage_metadata` is populated ONLY when BOTH `prompt_eval_count` and `eval_count` are strict non-negative `int`s; otherwise `usage_metadata is None`.

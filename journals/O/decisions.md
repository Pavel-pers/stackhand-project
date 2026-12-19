# Group O (Observability & Failure Analysis) — Decisions Log

## OD-001 · Governance, Ownership & Approved Runtime Configuration (2026-12-18)
- **Authority:** Root Agent `RD-008` + Owner approvals (2026-12-18).
- **Decisions:**
  1. Group O coordinates cross-group observability changes with owning Seniors (`U`, `A`, `H`, `I`, `E`) and owns integration/verification of `O-01..O-07`, `stackhand/observability/` (if needed for shared pure helpers), `pytests/observability/`, `runs/<o06-id>/failures/`, and `docs/plans/O/`.
  2. `O-06` evaluates leader **`stackhand-qwen38-27b:q8`** only on frozen open `0.5` (`154` tests, `215` variants, `489` planned runs under final `3/2/1` schedule); holdout/closed split is honestly reported as open/partial (absent in `0.5`).
  3. Manual R1 judge spot-check ledger is exported with full `O-07` keys (`0/N`, pending authors) and does not block `O-06`/`O-07` execution.
  4. Operator dashboard `O-05` is exposed as a standalone local read-only `/operator` route + `/api/operator/...` endpoints using local Apache ECharts SVG renderer (zero CDN), strictly separated from user chat.
  5. Stand Ollama `v0.40.21` (`e0e73013` / `llama.cpp b12973`) is patched on the GPU stand host for true `CLOCK_MONOTONIC` server-side TTFT emitted via service HTTP response headers without altering POST body or `stream=false`.

---

## OD-002 · Cross-Group Observability Contract Spec (`U`, `A`, `H`, `I`, `E`, `O`) (2026-12-18)

- **Authority:** Senior Group O (aligned with `RD-008`, `docs/plans/O/O-01..O-05.md`, `REUSE.md`, `OSS.md`, and `main@e516c85`).
- **Purpose:** Lock exact shared field names, event kinds, HTTP headers, SQLite extensions, safe projection models, and pure helper exports in `stackhand/observability/` so all six groups integrate with **zero schema drift** and **zero backward-compatibility breaks**.

### 1. Package Ownership & Import Hygiene
- **Group O owns:** `stackhand/observability/` and `pytests/observability/` (plus `journals/O/`).
- **Peer groups own:** `U` -> `stackhand/app/`, `A` -> `stackhand/agents/`, `H` -> `stackhand/handles/`, `I` -> `stackhand/inference/`, `E` -> `stackhand/eval/`. Peer groups import shared pure contracts/helpers directly from `stackhand.observability.*` after merge to `main`.
- **Client-mode import firewall (`OSS.md#lib-02b`, `RD-008`):**
  - `stackhand/observability/__init__.py` MUST NOT eagerly import `openinference` or `phoenix`.
  - `stackhand.observability.openinference` is imported ONLY inside `env="eval"` code paths (and rejects `env="client"` at call time with `ValueError`).
  - `stackhand.observability.phoenix` imports `phoenix.client` lazily inside functions (since `arize-phoenix-client` is a `dev` optional dependency) and provides an identical normalized `httpx` fallback path.

### 2. Request Root Correlation, Schema Versioning, SQLite Tables & Timekeeping (`U`, `A`, `I`, `E`, `O`)
- **Schema version:** Bump `SCHEMA_VERSION` from `1` -> **`2`** (`OBSERVABILITY_SCHEMA_VERSION = 2`) on new events. Legacy `schema_version = 1` rows remain readable and are explicitly flagged `correlation_status = "legacy_uncorrelated"` (`incomplete = True`) without heuristic stitching (`O-01-T08`). Group U runs an idempotent `ensure_schema(engine)` migration (strictly on read-write connections) to add nullable/defaulted columns on existing DBs.
- **Canonical Enums (exported from `stackhand.observability.contracts`):**
  - `TraceMode = Literal["otel_eval", "local_client", "eval_untraced"]`
  - `ClockSource = Literal["wall_utc", "explicit_utc", "scenario_clock", "legacy_unknown"]`
  - `DurationReason = Literal["boundary_lost", "wait_boundary_lost", "process_changed", "unterminated", "not_applicable", "not_measured"]`
  - `CorrelationStatus = Literal["correlated", "legacy_uncorrelated", "unbound", "incomplete"]`
  - `RequestKind = Literal["work_prompt", "add_session", "preflight", "delete", "eval_node_isolate", "eval_system", "replay"]`
- **SQLite extensions (Group U):**
  1. **`journal_events` added columns:**
     - `request_id: str | None` (indexed) — server-issued opaque request root ID. Empty `work` chat creation (`session.opened`) and standalone unbound events have `request_id = None, trace_id = None` (invariant 1: empty `work` chat does not consume a task, preserving `test_config_telemetry.py:392`). Accepted `prompt` (`work`), accepted `add` session, `preflight`, `delete`, and direct `eval` technical roots allocate `request_id` + `trace_id`. Late `feedback` correlates to the original answered message's `request_id` & `trace_id` without modifying its `duration_ns` or reopening it (`O-01-T05`).
     - `parent_span_id: str | None` (16-hex for child spans in `otel_eval`; `None` for unique root span and non-OTel modes)
     - `trace_mode: str | None` (`"otel_eval"` -> 32-hex OTel `trace_id` + `span_id`; `"local_client"` / `"eval_untraced"` -> local opaque `trace_id = "local-<32hex>"`, `span_id = None`, `parent_span_id = None`)
     - `observed_at_utc: str | None` — real wall-clock UTC (`YYYY-MM-DDTHH:MM:SS.ffffffZ`) captured ONCE on first observation in `JournalStore`, independent of scripted `ts`, preserved unchanged on idempotent retries (`O-01` item 5, `O-01-T03`)
     - `clock_source: str | None` (`ClockSource`) — preserves scenario clock `ts` for `O-04` replay while `O-05` slices by `observed_at_utc` (and verifies legacy UTC per `O-05-T09`)
     - `duration_ns: int | None`, `duration_reason: str | None` (`DurationReason`)
     - `content_hash_version: int` (default `1`; bumped to `2` for v2 fingerprint excluding auto-IDs/`observed_at_utc` and distinguishing `ts_explicit: true/false`)
     - `sli_excluded: bool` (default `False` / `0`; set `True` for `eval_node_isolate`, `eval_system`, and `replay` so `VIEW ev` filters `WHERE je.is_fixture = 0 AND COALESCE(je.sli_excluded, 0) = 0`, preserving all existing `VIEW ev` columns in exact order and appending new columns at the end)
  2. **`request_records` table (Group U):**
     `request_id` (PK), `env`, `scope_kind`, `scope_id`, `session_id`, `operation_id`, `preflight_operation_id` (links `add` session to successful preflight, distinct from install `operation_id`), `request_kind`, `trace_id`, `root_span_id`, `trace_mode`, `process_instance_id`, `started_at_utc`, `started_mono_ns`, `ended_at_utc`, `ended_mono_ns`, `outcome`, `close_reason`, `response_message_id`, `duration_ns`, `duration_reason`, `wait_ns`, `wait_reason`, `minimal_e2e_ns`, `minimal_e2e_reason`, `minimal_e2e_method`, `eval_unit_ref`, `repeat_no`, `sli_excluded`.
  3. **`request_waits` table (Group U):**
     PK `(request_id, wait_id)`, `wait_kind` (`"question" | "card"`), `presented_mono_ns`, `resolved_mono_ns`, `close_kind`, `process_instance_id`. Pause between `work` prompts (`wait_prompt`) is NOT recorded as a request wait (`O-01-T01`). Deleting/corrupting a wait boundary in `request_waits` makes ONLY `wait_ns = None` (`wait_reason = "wait_boundary_lost"`) while leaving `duration_ns` intact.
- **Explicit parent telemetry context & OTel SDK 1.46.1 isolation (`01.1`, `01.2`, `01.6`, `02.1`, `03.1`):**
  - `TelemetryParentContext(request_id, trace_id, trace_mode, root_span_id, parent_span_id, parent_span=None)` is passed **separately** from child event `span_id`. Callers NEVER pre-populate child `span_id` before `JournalStore` opens the child span.
  - Inside `JournalStore`, `BEGIN IMMEDIATE` idempotency check (`event_id` + versioned content fingerprint with `ts_explicit: bool`) runs **BEFORE** `_prepare_telemetry_for_append` and `tool.finished` enrichment (`01.2`, `O-01-T03`; applies uniformly to `append`, `record_feedback`, `record_system_error_safe`). Duplicates return original `(scope_kind, scope_id, seq)` + original `observed_at_utc` with 0 new spans and 0 duplicate JSON log lines.
  - Active span registry keys in `JournalStore`:
    - Request root: `(scope_kind, scope_id, request_id)`
    - Turn: `(scope_kind, scope_id, request_id, role, run_id or "", turn_id)`
    - Model attempt: `(scope_kind, scope_id, model_call_id, attempt_no)`
    - Tool execution: **`(scope_kind, scope_id, run_id or "", call_id)`** (fixes same-`call_id` cross-run collision `O-01-T04`, `O-03-T02`)
    - Agent run: `(scope_kind, scope_id, run_id)` (parented under `delegate` tool span `(scope_kind, scope_id, parent_run_id or "", parent_call_id)`).
  - Request root OTel span opens with `Tracer.start_span(..., context=Context())` (detaching any ambient HTTP/ASGI span) and carries opaque `session.id` (`01.1`).
  - **OTel SDK `1.46.1` env-leak firewall (Group U `telemetry.py`):** use `Resource({...})` (NOT `Resource.create(...)` which pulls `OTEL_RESOURCE_ATTRIBUTES`/`OTEL_SERVICE_NAME`), pass an isolated `requests.Session` with `trust_env=False` and disabled redirects to `OTLPSpanExporter`, and explicitly block `OTEL_EXPORTER_OTLP_*HEADERS` env leakage. In `create_app(env="client", journal=...)`, validate injected `JournalStore` against `eval`/active telemetry; wrap `LangGraphSessionRunner.start/resume` in `langsmith.tracing_context(enabled=False)`; clear active spans/requests on `/internal/sandbox/reset`.
- **New event kinds added to `VALID_EVENT_KINDS` (16 existing -> 23 total; waits live in `request_waits` + optional `wait.*` if emitted):**
  1. `request.started`: `{request_id, request_kind, trace_mode, command_id, preflight_operation_id, eval_unit_ref, repeat_no, sli_excluded, started_mono_ns, process_instance_id}`
  2. `request.finished`: `{request_id, outcome, close_reason, response_message_id, duration_ns, duration_reason, wait_ns, wait_reason, minimal_e2e_ns, minimal_e2e_method, minimal_e2e_reason}`
  3. `turn.started`: `{role ("orchestrator"|"local"|"inspector"|"curator"), turn_id, run_id, parent_call_id, server_id, node_name, started_mono_ns, process_instance_id}`
  4. `turn.finished`: `{role, turn_id, run_id, parent_call_id, server_id, node_name, outcome, duration_ns, duration_reason, next_node, transition_reason, wait_id, close_reason, model_call_id, call_id, action_name, first_problem, first_problem_path, error_code}`
  5. `state.read`: `{scope, role, turn_id, run_id, field_name, source, source_version, safe_summary, snapshot_event_id, snapshot_sha256}`
  6. `state.write`: `{scope, role, turn_id, run_id, call_id, phase ("proposed"|"applied"|"rejected"), field_name, version, before_safe, after_safe, snapshot_event_id, next_node, transition_reason, wait_id, close_reason}`
  7. `ssh.attempt`: `{attempt_no (0=key_parse_error, 1..2=connect), outcome ("ok"|"auth_rejected"|"host_key_rejected"|"timeout"|"unreachable"|"key_parse_error"|"cancelled"), duration_ns, terminates_retry, error_code}`
- **Session & sender monotonic timing:**
  - `session.closed` adds `session_duration_ns: int | None`, `session_duration_reason: str | None`.
  - Sender minimal path (`i11_runner.py` / `01.4`) records via `record_add_step(step="minimal_e2e_measurement", details={"request_command_id", "path_kind", "minimal_e2e_ns", "minimal_e2e_method": "sender_monotonic_ns", "minimal_e2e_missing_reason"})` and/or binds directly to `request_records` by `request_id` or `request_command_id`.
  - Missing/cross-process boundaries ALWAYS produce `None` + explicit `DurationReason`. Never subtract `ts` or UTC timestamps for durations.

### 3. Role Turns, Agent Runs, Tool Execution, SSH & Add Lifecycle (`A`, `H`, `U`, `E`)
- **Role normalization (`O-02`):** `normalize_role_name("local_agent") -> "local"`. Step key for `O-05`: `(trace_id, role, run_id or "", turn_id)`.
- **Shared turn boundary (`02.1`):** Group A exposes shared `begin_role_turn(...) -> RoleTurnHandle` (with `.record_state_reads(...)`, `.record_state_writes(...)`, `.finish(...)`) called by `execute_role_turn`, `work_graph.py`, `add_graph.py`, `local_agent.py`, and direct `E` runners (`run_node_isolate_variant`, `run_system_i06_scenario`) **after** open-session guard and **before** `assemble_*_input` (`O-02-T06`, `O-02-T13`), passing explicit `TelemetryParentContext` separately from child `trace_id`/`span_id`.
- **Curator card & Inspector artifact (`02.2`, `O-02-T03`, `O-02-T12`):**
  - `InspectorArtifact` adds `artifact_version` and `submit_call_id` to link Inspector `submit` to Curator's `assemble_curator_input` `state.read`.
  - Curator card records `state.write(phase="proposed", call_id=...)` at `curator_turn` and `state.write(phase="applied", ...)` + quota charge ONLY after `verify_manifest_rights` succeeds (or `phase="rejected"` on failure / `last_card`).
- **`agent.finished` & `O-03-T11` subgraph `model_limit`:**
  - Explicit top-level fields: `outcome: Literal["answer", "escalate", "closed"]`, `escalation_kind: str | None`, `close_reason: str | None`, `closed_event_id: str | None`, `duration_ns: int | None`.
  - When local agent hits 100th send (`model_limit`): last reply validation is saved with `executed=False`; session closes with `session.closed(reason="model_limit")`; child emits `agent.finished(outcome="closed", close_reason="model_limit", closed_event_id=...)`; parent `delegate` does **NOT** emit a synthetic `tool.finished` or escalation. Group U exposes `JournalStore.close_interrupted_tool_span(scope_kind, scope_id, *, run_id=None, call_id, close_reason, closed_event_id=None)` (and auto-closes open `delegate` spans on `session.closed`) tagging `stackhand.interrupted=True`, `stackhand.close_reason`, `stackhand.closed_event_id` for both `SessionManager` and direct graph runs.
- **Tool execution (`O-03`, `03.3`–`03.5`, `04.4`):**
  - `tool.started` adds `tool_class: Literal["role_action", "delegate", "handle_a", "handle_b", "handle_insp"]` and allowlisted `safe_input: dict[str, Any]`.
  - `tool.finished` adds `tool_class`, `executed: True`, `outcome: Literal["ok", "error"]`, `duration_ns: int | None`, `wire_str: str | None` (exact `Observation.wire()` / `HandleError.wire()` captured BEFORE `_canonical_json` sorting, equal to `ExecutedActionEvent.result_content` — **protected journal & O-04 bundle ONLY, strictly excluded from JSON logs & OTel spans**), `telemetry_meta: dict[str, Any] | None` (forwarded from Group H `result.telemetry_meta` / `HandleTelemetryMeta`: source kind, `observed_at`, window bounds, `CoverageEvaluation` intervals captured BEFORE HTTP status filter in `web_errors`, `gap_count`, `has_warnings`, `truncated` — sidecar outside `Observation.wire()` so H's wire schema is unchanged), and allowlisted `safe_output: dict[str, Any]` for OpenInference `output.value`.
  - `03.5` early `invalid-param` alignment (`A` & `E`): `InspectorHandleDispatcher.execute`, `LocalHandleDispatcher.execute`, and `EvalJournalDispatchSink.on_tool_finished` (`runner.py:957-972`) MUST reject invalid params (e.g. NUL byte) BEFORE invoking any fixture override -> 0 override calls, `is_fixture=False`, `fixture_ref=None`.
- **SSH attempts (`03.2`, Group H `H-P14` + Group A + Group U):**
  - Group H exposes `SshConnectAttempt(attempt_no, duration_ns, outcome, terminates_retry)` + `collect_ssh_attempts()` context manager on `HostReader._connect` (measuring only `await asyncssh.connect(...)` monotonically, excluding retry sleep; zero IPs/usernames/keys/exception text).
  - Group A forwards collected `SshConnectAttempt` records into `JournalStore` as `ssh.attempt` events AND via `ActiveTelemetrySpan.add_event("ssh.attempt", attributes={...})` (strictly allowlisted) on the active calling TOOL/operation span in `otel_eval` (0 spans in `client`, 0 increment to tool call count).
- **`add.step` enrichment (`03.6`, `03.7`, `O-03-T06..T09`):**
  - Always carry `operation_id`, `server_id`, `card_revision`, `manifest_version`, `preflight_operation_id` where applicable.
  - Group U adds `mandatory_inputs` (per-mandatory-input verification list `{profile, src, kind, v, site, target, input, observed, new_write, matched}`) directly onto `InstallReceiptValidationResult` (single source of truth).
  - `install` / `install_reconcile`: `reported_outcome`, `validated_outcome`, `receipt_valid`, `receipt_reason`, `mandatory_inputs`, `applied`, `residual`, `failure_step`, `missing_sources`, `needs_reconciliation`.
  - `commit_reconcile` / `commit_compensate`: `tx_completed`, `reconcile_status`, `can_compensate`, `intent_present`, `intent_server_id_matches`, `intent_operation_id_matches`, `compensation_executed`, `compensation_outcome`, `needs_reconciliation`. **Compensation guard (`03e` / `O-03-T08`, fixes `add_graph.py:3350-3355,3479-3483`):** execute compensation ONLY when `tx_completed and reconcile_status == "absent" and can_compensate and intent is not None and intent.server_id == verified.server_id and intent.operation_id == verified.operation_id`.
  - `server.deleted`: `delete_operation_id`, `install_operation_id`, `server_id`, `manifest_version`, `db_deleted`, `host_reachable`, `cleanup_outcome`, `residual`, `warning_code`, `warning_shown`.
- **In-memory replay sentinel credentials (`04.6`):**
  - `ReplaySentinelCredentials` in `stackhand.observability.contracts`: frozen in-memory sentinel (`is_replay_sentinel: Literal[True] = True`, `label: str = "replay_in_memory_only"`), accepted ONLY by offline O-04 replay adapters (and recognized by `add_graph.py` ONLY when an explicitly injected offline replay adapter/installer is active), strictly rejected by live `HostReader`/`SystemToolkitInstaller`/`ServerRepository`; live `credentials=None` continues returning `internal_error`.

### 4. Inference Attempts, TTFT HTTP Headers, GPU & Dispatch Validation (`I`, `U`, `E`, `O`)
- **`model.preflight` & `model.started`:** add `attempt_id: str | None` (opaque `X-Stackhand-Attempt-Id`), `request_body_sha256: str | None`, `model_hash: str | None`, `runtime_tag_digest: str | None`, `prompt_hash: str | None`, `seed: int | None`.
- **`model.finished`:** add:
  - `attempt_id: str | None`
  - `http_status: int | None` (actual HTTP code on BOTH `Reply` and `Failure` — `02.6` / `O-02-T09`).
  - `output["raw_ollama_tool_calls_json"]: str | None` (key-order-preserving JSON string captured before `_canonical_json` — **protected journal & O-04 bundle ONLY, strictly excluded from JSON logs & OTel spans**).
  - **TTFT HTTP headers (`RD-008`, `02.6`, `02e`):**
    - Request header: `X-Stackhand-Attempt-Id: <opaque_attempt_id>` (format `att-<32hex>`, outside POST JSON body; `stream=false` unchanged).
    - Response headers:
      - `X-Stackhand-Attempt-Id`
      - `X-Stackhand-Ttft-Start-Monotonic-Ns`
      - `X-Stackhand-Ttft-First-Token-Monotonic-Ns`
      - `X-Stackhand-Ttft-Clock` (canonical value: `"linux_clock_monotonic"`)
      - `X-Stackhand-Ttft-Measurer` (canonical value: `"ollama_0.40.21_llamacpp_b12973_v1"`)
    - Journal `model.finished` fields: `attempt_id`, `ttft_start_monotonic_ns`, `ttft_first_token_monotonic_ns`, `ttft_ns`, `ttft_clock`, `ttft_measurer`, `ttft_missing_reason`.
    - Validation via `stackhand.observability.ttft.parse_ttft_response_headers`: verifies attempt ID match, compatible clock, recognized measurer, both strict non-negative integers, and `first_token >= start`; ANY failure yields `ttft_ns = None` with exact `ttft_missing_reason` (`"attempt_id_missing"`, `"attempt_id_mismatch"`, `"clock_missing"`, `"clock_incompatible"`, `"measurer_missing"`, `"measurer_unrecognized"`, `"start_mark_missing"`, `"first_token_mark_missing"`, `"both_marks_missing"`, `"invalid_timestamp_format"`, `"non_monotonic_order"`, `"not_supported_fixture"`, `"transport_error_no_response"`).
  - **GPU & cost fields (`02.7`, `O-02-T08`, `T11`, `O-05-T08`):**
    - `gpu_source: str | None` (e.g. `"nvidia_smi_l40_100ms"`), `gpu_sample_count: int | None`, `gpu_complete: bool | None`, `gpu_missing_reason: str | None`, `active_gpu_time_ns: int | None` (synced with legacy `gpu_ns` / `gpu_time_ns` aliases when `gpu_complete is True`), `util_weighted_gpu_time_ns: int | None`, `gpu_rate_usd_per_hour: float | None`, `gpu_rate_source: str | None`, `gpu_cost_usd: float | None` (`active_gpu_time_ns * gpu_rate_usd_per_hour / 3_600_000_000_000` iff `gpu_complete is True` and both numeric; `None` otherwise — NEVER `0.0` on missing measurement).
- **`model_dispatch_validations` & `VIEW ev` (`05.2`, `O-05-T12`):**
  - `_upsert_dispatch_validation_in_session` checks conflict across ALL fields (`format_valid`, `fmt_json`, `fmt_schema`, `executed`).
  - `VIEW ev` preserves all existing columns in exact order and appends `request_id`, `trace_id`, `trace_mode`, `parent_span_id`, `call_id`, `observed_at_utc`, `clock_source`, `duration_ns`, `duration_reason`, `fmt_json`, `fmt_schema`, `executed` while filtering `WHERE je.is_fixture = 0 AND COALESCE(je.sli_excluded, 0) = 0`.
  - For `schema_version >= 2`, `format_valid`/`fmt_json`/`fmt_schema`/`executed` come strictly from `model_dispatch_validations` (or O-04 validation snapshot) with NO `COALESCE` or `tool.finished` fallback masking missing/conflicting rows.

### 5. Strict Safe JSON Logging (`01b`), OpenInference (`02b`/`03a`), JSON Pointer (`03d`) & Phoenix Tree Verifier (`01c`/`01.7`)
Exported by `stackhand/observability/` (pure, zero side effects, directly imported by `U`/`A`/`H`/`I`/`E`):
1. **`stackhand.observability.contracts`**: Enums/Literals (`TraceMode`, `ClockSource`, `DurationReason`, `CorrelationStatus`, `RequestKind`, `ToolClass`, `NormalizedRole`), `OBSERVABILITY_SCHEMA_VERSION = 2`, `TTFT_HEADER_*` constants, `normalize_role_name`, `TelemetryParentContext`, `SshAttemptRecord`, `ReplaySentinelCredentials`, `SpanTriple`, `TraceGap`, `SpanTreeVerificationResult`, `TraceLookupReport`, safe technical ID validators.
2. **`stackhand.observability.safe_log`**:
   - `SafeLogRecord(BaseModel)` (alias `SafeJsonLogEntry`, `ConfigDict(strict=True, extra="forbid")`): `log_version=1`, `observed_at_utc`, `level`, `env`, `logger`, `event`, plus strictly allowlisted optional technical fields (`trace_id`, `trace_mode`, `request_id`, `scope_kind`, `scope_id`, `unbound`, `step`, `outcome`, `reason_code`, `event_id`, `span_id`, `parent_span_id`, `seq`, `fallback`, `role`, `turn_id`, `run_id`, `call_id`, `model_call_id`, `attempt_no`, `http_status`, `http_method`, `http_route`, `duration_ns`, `is_fixture`, `incomplete`, `needs_reconciliation`, `tracing_enabled`, `phoenix_configured`, `external_judge_allowed`, `port`).
   - `SafeSpanAttributes(BaseModel)` (`strict=True, extra="forbid"`) + `validate_span_name(name: str) -> str` + `validate_span_event_attributes(name: str, attrs: Mapping[str, Any]) -> dict[str, Any]` for allowlisted OTel span & `Span.add_event` projection (`model_dump(exclude_none=True)`).
   - `SafeJsonLoggingFilter(logging.Filter)`: Python 3.12 record-replacing filter that NEVER calls `record.getMessage()` on arbitrary untrusted records, strips `args`/`exc_info`/`extra`, validates strictly via `SafeLogRecord`, runs second-line secret/marker scan, and on ANY error emits constant-code safe entry (`event="log.projection_rejected"`, `reason_code="log_projection_failed"`, `unbound=True`, `seq=None`).
   - `SafeJsonPassthroughFormatter(logging.Formatter)`: emits pre-validated JSON message line verbatim (or rejects unprojected records with constant safe fallback).
3. **`stackhand.observability.openinference`** (eval-only, never eagerly imported):
   - `build_token_count_attributes(prompt_eval_count, eval_count, *, env="eval") -> dict[str, Any]`: emits `llm.token_count.prompt` if non-None (preserving `0`), `llm.token_count.completion` if non-None (preserving `0`), and `llm.token_count.total` ONLY when BOTH are non-None.
   - `build_llm_span_attributes(*, env="eval", model_name, prompt_eval_count=None, eval_count=None, safe_input=None, safe_output=None, session_id=None, metadata=None, ...) -> dict[str, Any]`: combines `get_span_kind_attributes(LLM)`, `get_llm_attributes`, `get_llm_token_count_attributes`, `get_input_attributes`/`get_output_attributes` (`application/json`), `get_session_attributes` — strictly on allowlisted non-secret dicts, never emitting raw prompts/thinking/messages/keys/`fixture_ref`.
   - `build_tool_span_attributes(*, env="eval", tool_name, safe_input=None, safe_output=None, session_id=None, metadata=None, ...) -> dict[str, Any]`: combines `get_span_kind_attributes(TOOL)`, `get_tool_attributes(name=tool_name, parameters=safe_input_or_empty)` (respecting `0.1.86` required `parameters`), `get_input_attributes`/`get_output_attributes` (`application/json`).
   - `build_chain_or_agent_span_attributes(*, env="eval", kind, session_id=None, safe_input=None, safe_output=None, ...) -> dict[str, Any]`.
4. **`stackhand.observability.pointer`** (`03d`):
   - `MISSING` sentinel (distinct from `None`), `build_json_pointer(parts) -> str`, `resolve_evidence_pointer(payload, pointer) -> PointerResolutionResult` (rejects `-` `EndOfList` and malformed pointers via `jsonpointer==3.12`), `verify_evidence_value(payload, pointer, expected) -> EvidenceCheckResult` (strict JSON equality distinguishing `bool`/`int`/`str`).
5. **`stackhand.observability.phoenix`** (`01c` / `01.7` / `05.7`):
   - `normalize_phoenix_span(raw_span) -> SpanTriple` (normalizes both `/spans` `parent_id` and `/spans/otlpv1` `parent_span_id`, `"" -> None`).
   - `fetch_phoenix_trace_spans(base_url, *, project_identifier="default", trace_id, limit=None, timeout_s=5.0, headers=None, mode="auto", transport=None) -> PhoenixFetchResult`: supports `mode="phoenix_client"` (`arize-phoenix-client` with injected `httpx.Client(base_url=..., trust_env=False, follow_redirects=False, headers=allowed, timeout=...)`), `mode="httpx"` (paginating `/v1/projects/{id}/spans` with `trace_id` & `cursor=next_cursor`, or `/v1/projects/{id}/spans/otlpv1`), and `mode="auto"`; strictly blocks env proxies and env headers (`O-01-T04`), closes client deterministically.
   - `verify_span_tree(expected_spans, observed_spans, *, trace_id) -> SpanTreeVerificationResult`: checks exact `(trace_id, span_id, parent_span_id)` parity, unique root, acyclicity, reachability (zero orphans), missing/extra/parent-mismatch/duplicate detection.
   - `verify_phoenix_span_exists(base_url, *, project_identifier="default", trace_id, span_id, timeout_s=5.0, headers=None, mode="auto", transport=None)` (`05.7` drill-down).
6. **`stackhand.observability.ttft`** (`02.6` / `02e`):
   - `make_attempt_correlation_id() -> str` (opaque `att-<32hex>`), `build_ttft_request_headers(attempt_id) -> dict[str, str]`, `parse_ttft_response_headers(response_headers, *, expected_attempt_id, ...) -> TtftMeasurement`.

---

## OD-003 · Prototype `01c` (`arize-phoenix-client==5.1.0`) Accepted with Hermetic `httpx` Dual-Path Fallback (2026-12-18)
- **Verification:** `pytests/observability/test_o01_helpers.py` (`31 passed`, `ruff` & `mypy` 0 errors, commit `f0c556a`).
- **Findings:**
  1. `arize-phoenix-client==5.1.0` (`Client(http_client=http)` + `spans.get_spans(project_identifier=..., trace_ids=[tid], limit=N+1, timeout=...)`) passes the 101-span 2-page parity test, catches page-2 parent tampering and excess spans, respects `trust_env=False` & `follow_redirects=False` when given an explicit `httpx.Client`, and leaks 0 requests/headers to env proxies or env `PHOENIX_CLIENT_HEADERS`/`PHOENIX_API_KEY`/`OTEL_EXPORTER_OTLP_HEADERS`.
  2. Two constraints handled in `stackhand/observability/phoenix.py`: (a) `arize-phoenix-client` lives in `[project.optional-dependencies].dev`, so it is imported lazily inside `_fetch_via_phoenix_client` (never at package top-level or in `client` mode); (b) `ServerVersionGuard` queries `GET /arize_phoenix_version` (`>= 13.9.0` for `trace_ids`) and `Spans.get_spans` requires a finite integer `limit`, so `mode="auto"` falls back seamlessly to `mode="httpx"` when the package is absent, server version is older, or `limit=None` full-cursor excess draining is requested.
  3. All three readers (`phoenix_client`, `httpx` `/spans`, `httpx_otlpv1` `/spans/otlpv1`) normalize to identical `SpanTriple(trace_id, span_id, parent_span_id)` verified by one shared `verify_span_tree(...)`.

---

## OD-004 · O-07 Failure Analysis, Postmortem & Reproducible Design §9.4–9.5 Generator Architecture (2026-12-18)
- **Implementation:** `stackhand/observability/failures.py` + `stackhand/observability/templates/{_macros,failures_index,failure_case,incident_postmortem,design_section_9_4_9_5}.md.j2` + `pytests/observability/test_o07_failures.py` (`group-O-code@45a0eff`, `O-07-T01..T09` verified).
- **Key Architectural Decisions:**
  1. **Zero-Impact Client Firewall:** `stackhand/observability/__init__.py` does NOT import `failures.py`; `failures.py` loads `markdown-it-py` (`dev` dep) and `stackhand.{eval,app}.*` lazily via `importlib.import_module`. Subprocess check proves importing `stackhand.observability` + `stackhand.observability.failures` loads 0 `openinference`, `phoenix`, `opentelemetry`, or `markdown_it` modules.
  2. **Hardened Fail-Closed Guarantees Around Group E Helpers:**
     - `prove_missing_required_action` inspects raw pre-normalization events (rejecting synthesized `event_id`/`seq`) and defaults `extraction_verified=False` (`O-07-T03`).
     - `extract_failure_inventory` preserves RB `first_divergence` when `reply_absent=True` with 0 judge invocations (`O-07-T05`) and captures format errors even on passing tasks (`07.1`).
     - `audit_r1_manual_verification_by_key` matches on full 11-field `R1VerdictKey`, catching duplicate marks (`1/2`, `O-07-T09`).
     - `attribute_tool_or_delegate_failure` fails closed as `ambiguous` unless explicit `(run_id, call_id)` is passed (`O-07-T06`).
  3. **Public Holdout Firewall (`07b`) & Disclosure Tracking (`07.6`):** `PublicHoldoutOutcomeRow(ConfigDict(strict=True, extra="forbid"))` requires non-empty `context["allowed_pairs"]`, rejects secret/IP/holdout markers, dumps strictly `{public_id, outcome}`, and `validate_public_holdout_rows` emits only constant `PUBLIC_ROW_VALIDATION_ERROR_CODE` without leaking Pydantic `.errors()` input data. `DisclosureRegistry` tracks `evaluation` vs `tuning_disclosure` separately and rejects entire disclosed families (including paraphrased new hashes).
  4. **Deterministic Jinja2 (`StrictUndefined`) + `markdown-it-py` Bidirectional Audit (`07a`/`07c`):** Pre-render explicit-null-without-reason guard + deterministic sorting guarantee byte-identical Markdown output on shuffled inputs; `verify_rendered_o07_bundle` parses rendered tables/links via `MarkdownIt("commonmark").enable("table")` (handling escaped `\|`) and runs double `Counter` parity across documents AND nested criteria/facts.

---

## OD-005 · Strict v2 Offline Replay Bundle Format (`O-04` Part 1), Registry Anchor & Isolation Guardrails (2026-12-18)
- **Implementation:** `stackhand/observability/replay_bundle.py` + `pytests/observability/test_o04_bundle.py` (`group-O-code@f63fda8`, merged with `main@6a185f3`; `27` new tests, `77/77` observability + replay tests green, `ruff`/`mypy` 13 files clean).
- **Bundle Contract (`BUNDLE_SCHEMA_VERSION = 2`):**
  1. **8 required data files + strict single-listing `bundle_inventory.json`:** `manifest.json`, `events.json`, `completeness.json`, `trace_tree.json`, `state_snapshots.json`, `model_dispatch_validations.json`, `receipts.json`, `clocks.json` — pure stdlib BagIt-style SHA-256 + byte-size manifest (avoiding `bagit`'s `os.chdir()` side effects and v0.97 duplicate-line warnings) paired with external `BundleRegistryAnchor` (`expected_inventory_sha256`), catching re-checksummed `parent_call_id` tampering (`O-04-T06`).
  2. **Strict JSON & Secret Firewall:** `loads_json_strict` rejects duplicate JSON keys at any nesting depth (`DuplicateJsonKeyError`) and `NaN`/`Infinity`; `env == "client"` export & load are hard-blocked (`ClientBundleExportForbiddenError`); SSH keys/PEM/Bearer tokens are blocked (`BundleSecretLeakError`); legacy v1/partial bundles return `full_replay_verified=False, inspect_only=True`.
  3. **Full-Scope Continuity & 12-Axis Strict Compatibility:** Full-scope `seq` continuity and `completeness.json` bounds (`extraction_verified=True`) are checked BEFORE selecting `target_trace_id`; `check_manifest_compatibility` compares all 12 axes via `strict_json_equal` (rejecting `0 == False` and `11 == 11.0`); `model_dispatch_validations.json` preserves `NULL`s strictly without coercion; `clocks.json` isolates `scenario_ticks` from preserved `original_timing` (`observed_at_utc`, `duration_ns`, `wait_ns`, `minimal_e2e_ns`).
  4. **Semantic vs Raw Byte Parity & 5-Boundary Isolation Guard (`04.4`, `04.7`):** `compare_json_and_raw_bytes` separates semantic JSON equality from raw byte parity (catching key-reordering before the next model turn); `ReplayIsolationGuard` lazily patches all 5 live boundaries (`OllamaAttempt._attempt_prepared_unlocked`, `CodexJudgeClient.invoke`, `asyncssh.connect`, `SystemToolkitInstaller.{install,reconcile_install,compensate_install,compensate}` + `SystemServerRemover.remove`, and `OTLPSpanExporter.export`), increments counters BEFORE raising `ExternalBoundaryViolationError` (catching swallowed exceptions), and includes `run_positive_self_test()` proving all 5 counters increment to `1` (`O-04-T08`). `StrictSequenceClock` wraps `unittest.mock.Mock(side_effect=...)` raising `ReplayClockExhaustedError` cleanly inside `async def` (PEP 479 safe).
  5. **Client Import Firewall Preserved:** `stackhand/observability/__init__.py` untouched; importing `stackhand.observability` + `stackhand.observability.replay_bundle` loads 0 `openinference`, `phoenix`, `opentelemetry`, `markdown_it`, `httpx`, `asyncssh`, `stackhand.app`, or `stackhand.eval` modules.

---

## OD-006 · CP-O1 Unified Closed 30-Code `TTFT_MISSING_REASONS` Allowlist & 5 Resolved Cross-Group Findings (2026-12-18)
- **Context:** Full 35-check CP-O1 cross-group integration testing (`pytests/observability/test_cp_o1_acceptance.py`, `group-O-code@bd49dfb` atop `main@0f7d4b2`) surfaced and drove root-cause fixes for 5 genuine cross-group bugs across `U`, `A`, `H`, `I`, and `O`:
  1. **Finding 1 (`O-03-T11`, `A-13`):** `work_graph.py:execute_delegate` prematurely closed `delegate` TOOL span with `closed_event_id=None` before `SessionManager` emitted `session.closed`; fixed with `if runtime is None:` guard so `stackhand.tool.delegate` carries exact `stackhand.closed_event_id == session.closed.event_id`.
  2. **Finding 2 (`O-03 #1` / `O-03-T13`, `U-P12`):** `TelemetryRecorder.start_tool_span` & `JournalStore._finalize_telemetry_after_append` omitted `stackhand.turn_id` and terminal `stackhand.event_id`; fixed across `tool`/`model`/`turn`/`agent`/`request` spans and verified on all 36 H15 handles.
  3. **Finding 3 (`O-02-T09`, Group O `bd49dfb`):** Group I (`inference/types.py`, `turn.py`, `scripted.py`, `o02_t09_live.py`) emits 17 safe fixed technical `ttft_missing_reason` codes (`missing_headers`, `missing_attempt_id`, `missing_clock`, `incompatible_clock`, `missing_measurer`, `unrecognized_measurer`, `missing_start_mark`, `malformed_start_mark`, `missing_first_token_mark`, `malformed_first_token_mark`, `attempt_cancelled`, `fixture_or_no_http`, `scripted_attempt`, `attempt_failed_{network,timeout,http,protocol}`) alongside Group O's 13 OD-002 codes. **Decision:** Unify `TtftMissingReason` / `TTFT_MISSING_REASONS` in `stackhand/observability/contracts.py` into a **strictly closed 30-code allowlist** (`ConfigDict(strict=True, extra="forbid")` on `SafeSpanAttributes`, zero free text/IPs/secrets allowed), preserving 1-to-1 verbatim parity between SQLite `model.finished` and exported Phoenix LLM spans without breaking `o02_t09_live.py` or `ttft.py`.
  4. **Finding 4 (`O-01-T02`, `U-P13` + `A-14` + `H-P15`):** `SessionManager.create_session(mode="add")` & `add_graph.py` reused `admission.operation_id` as `install_operation_id`; fixed so `preflight_operation_id` and `install_operation_id` (`op-install-*`) are strictly distinct across session, `InstallIntent`, installer, and `add.step`.
  5. **Finding 5 (`O-03-T12`, `U-P13`):** `ReplayToolRecord.wire_content()` re-serialized reordered dict instead of persisted `payload["wire_str"]`; fixed so `ReplayToolRecord.wire_content() == ToolMessage.content` byte-for-byte (with legacy v1 fallback).

---

## OD-007 · CP-O2 Joint Reconciliation & 6 Resolved Pre-Flight Cross-Group Seam Bugs (`O-04 || O-05 -> O-06 -> O-07`) (2026-12-18)
- **Context:** End-to-end CP-O2 pre-flight reconciliation (`pytests/observability/test_cp_o2_acceptance.py`, `group-O-code@bce1fe3` atop `main@4157622`) verified post-SQLite-wipe offline replay (`O-04`), exact bit-for-bit `O-05` bundle-vs-SQLite parity, `/api/operator/*` isolation, and full mini `O-06` -> `O-07` Markdown + `markdown-it-py` bidirectional verification — catching and closing **6 real cross-group seam bugs** prior to the live 489-run GPU evaluation:
  1. **Bug #1 (`I-14@50b245e`, Group I):** `validate_strict_manifest_schedule_and_params` crashed on real `E-F14` `build_reproducible_manifest` where `model.version="Q8_0"` (quantization) alongside `model.model_tag="stackhand-qwen38-27b:q8"`; fixed while retaining strict rejection of conflicting tags or missing `model_tag`.
  2. **Bug #2 (`E-F16@e97aa55`, Group E):** `results.py::_extract_measured_gpu_seconds` & `baseline_cycle.py::GpuSamplerHook.enrich_model_events` omitted `gpu_complete is False -> None` and `active_gpu_time_ns`; synced 1-to-1 with `U-P12` (`metrics.py`) & `I-13` (`summarize_cycle_gpu_costs`).
  3. **Bug #3 (`bce1fe3`, Group O `failures.py`):** `_build_design_context` / `_append_cost_bucket` upgraded to normalize real `E-F14` nested `cost_and_latency` (`physical_sends`, `tokens.*`, `duration.*`, `gpu.*`) and `manifest.model.{model_tag,candidate_id,name,runtime_tag_digest}`, rendering `NULL (<incomplete_reason>)` whenever `gpu.total_cost_usd is None` without ever substituting `measured_cost_usd` lower bound.
  4. **Bug #4 (`bce1fe3`, Group O `failures.py`):** `extract_failure_inventory` auto-collects v2 `model_dispatch_validations`, passes `schema_version=2` to `score_format_events`, surfaces missing-validation gaps into `open_gaps`, and populates `event_id`/`seq`/`trace_id`/`span_id`/`bundle_ref`/`bundle_sha256` on `FailureEvidenceRef`s for post-wipe `resolve_evidence_pointer` verification.
  5. **Bug #5 (`bce1fe3`, Group O `failures.py`):** `audit_r1_manual_verification_by_key` accepts both canonical `R1VerdictKey` keys (`split`, `tact`, `rubric_version`, `rationale`) and direct `E-F14` `export_first_pass_manual_verification_ledger` entries (`full_key`, `slice`, `turn_index`, `rubric_id`/`rubric_hash`, `review_basis`, nested `human_review`).
  6. **Bug #6 (`E-F17@2626a37`, Group E):** `run_system_i06_scenario` omitted `manifest_extra` (`seed`, `model_tag`, `sampling_params`) on strict v2 `O-04` bundle export, causing `areplay_trace_strict` to default missing `seed` to `42` and fail on any non-42 seed; fixed across `runner.py`, `baseline_executors.py`, and `strict_replay.py` (including `seed=0` & custom `model_tag`).

---

## OD-008 · Live Hotfix `O-Hotfix-1`: Shared `has_auth_scheme_secret` Replacing Loose `_AUTH_SCHEME_RE` (2026-12-18)
- **Incident:** Minute-3 live `O-06` audit caught `BundleSecretLeakError` on `init/e2e/1c-site/01-no-question[srv-1c]` because `_AUTH_SCHEME_RE` (`\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}`) in `safe_log.py` and `replay_bundle.py` matched natural-language prose `"basic checks"` inside Qwen3.8's `<think>` text.
- **Fix (`group-O-code@0fb9e23`):** Replaced both copies with a single shared `stackhand.observability.safe_log.has_auth_scheme_secret(text)` (re-exported in `stackhand.observability.__init__` and imported by `replay_bundle.py`):
  1. Always flags explicit `Authorization: Bearer/Basic <any>` headers.
  2. For standalone `Bearer <tok>` (`>= 6`) and `Basic <cred>` (`>= 8`), ignores plain lowercase/TitleCase alphabetic words (stripping sentence-final `.` only, preserving internal JWT dots) while flagging digits, token punctuation (`_`, `-`, `.`, `~`, `+`, `/`, `=`), ALL-CAPS, or mixed-case non-titlecase credentials, using lookahead + possessive quantifiers to eliminate backtracking and catch repeated keywords.
- **Verification:** `33` new auth-scheme prose + real-secret regression cases (`test_o01_helpers.py` + `test_o04_bundle.py`), `162 passed, 1 skipped` (`observability` + `test_o01_observability` + `test_secret_scrubbing`), `ruff`/`mypy` 16 files clean.

---

## OD-009 · Live Dry-Run Hotfix `O-Hotfix-2`: Public O-07 Prose Sanitization Without Weakening Leak Scanner (2026-12-19)
- **Incident:** Read-only O-07 dry-run on live `runs/o06-qwen38-27b/` (`220/489`, `211` case docs / `584` facts) passed 100% bidirectional parity, but 4 case docs tripped `scan_public_markdown_for_leaks` (`secret_or_ipv4_detected`) because Codex judge basis prose legitimately quoted synthetic RFC-1918 stand IPv4s (`10.0.1.12`, `10.30.3.10`).
- **Fix (`group-O-code@885edf2`):**
  1. Left `safe_log.py` and `scan_public_markdown_for_leaks` 100% untouched/unweakened (public Markdown still strictly rejects any unredacted IPv4 literal or secret under `enforce_leak_check=True`).
  2. Added `sanitize_public_prose_for_markdown(text)` in `stackhand/observability/failures.py` applied strictly at untrusted free-text public Markdown rendering boundaries (`_case_doc_to_template_dict`, `render_o07_bundle` index gaps, `_build_design_context`, `render_incident_postmortem_markdown`), redacting IPv4/IPv6 literals -> `[ip-redacted]` (including sentence-final IPv4s, while preserving 3-part versions `8.3.24`/`22.04.4`/`0.40.21`, 4-part builds `8.3.24.1548`, 5-part OIDs, floats, timestamps) and PEM/SSH/auth-scheme secrets -> `[redacted]` (preserving ordinary prose `"basic checks"`, `"bearer token"`, and never stripping caller `forbidden_markers`). Also extended `verify_rendered_o07_bundle` to scan `incidents/*.md`.
- **Verification:** Read-only live dry-run on `runs/o06-qwen38-27b/` (rendered to `/tmp`, cleaned up) -> `render_o07_bundle(enforce_leak_check=True)` + `verify_rendered_o07_bundle` passed `ok=True`, `211/211` doc parity, `584/584` fact parity, `0` leak findings across all `213` files (`4` IP-redacted files, `0` false-positive `[redacted]` files); `148 passed, 1 skipped` in `pytests/observability/`, `ruff`/`mypy` 16 files clean.

---

## OD-010 · Live Hotfix `O-Hotfix-3`: Arize Phoenix 22.3.0 Relay Project & Span Node ID Deep-Link Helpers (2026-12-19)
- **Incident:** Live `/operator` verification against Arize Phoenix `22.3.0` (`http://127.0.0.1:6006`) revealed `/projects/default/traces/<trace_id>?selectedSpanId=<hex>` fails Phoenix's Relay UI (`GraphQL: Unknown node: default`); Phoenix 22.3.0 requires Relay Global IDs (`project_node_id` from `GET /v1/projects`, e.g. `UHJvamVjdDox`, and `?selectedSpanNodeId={quote(span_node_id, safe="")}` from `raw_span["id"]`, e.g. `U3BhbjoxMjg5MA%3D%3D`).
- **Fix (`group-O-code@7d3c2f3`):** Extended `stackhand/observability/phoenix.py` (preserving client import firewall — `__init__.py` untouched, strict `trust_env=False, follow_redirects=False`, allowlisted headers, and 100% backward-compatible field order):
  1. Appended `span_node_ids: Mapping[str, str] = field(default_factory=dict)` to `PhoenixFetchResult`, populated in both `mode="httpx"` and `mode="phoenix_client"` with `lowercase_span_id -> raw_span["id"]` (`{}` in `httpx_otlpv1` / error paths).
  2. Added `resolve_phoenix_project_node_id(base_url, *, project_name="default", timeout_s=3.0, headers=None, transport=None) -> str | None` paginating `GET /v1/projects` with repeated-cursor guard and fail-soft `None` on errors.
  3. Added `build_phoenix_trace_url(base_url, *, project_node_id, trace_id, span_node_id=None) -> str` emitting `{norm_base}/projects/{quote(project_node_id, safe="")}/traces/{quote(trace_id.lower(), safe="")}` (+ `?selectedSpanNodeId=...` when present).
- **Verification:** Offline unit tests (`68 passed` in `test_o01_helpers.py`, `152 passed, 1 skipped` in `pytests/observability/`, `ruff`/`mypy` 16 files clean) + read-only live check against Phoenix `22.3.0` (`http://127.0.0.1:6006`: `default -> UHJvamVjdDox`, trace `588430c759accea0ce47d630bca6aeb9`, 48/48 spans mapped identically in `httpx` & `phoenix_client`).

---

## OD-011 · Phase O-07 Final Live Execution, OD-002 `state.write` Fix, SRE Postmortems & Design §9.4–9.5 / Canon Closure (2026-12-19)
- **Context:** Executed the complete `O-07` pipeline against the finished `489/489` live `O-06` leader run `runs/o06-qwen38-27b/` (`stackhand-qwen38-27b:q8`, `digest=fc2c2411…`, `pending_judge=0`), reconciled 1-to-1 with Group I's independent `I12` audit (`Wave I-15`, `2,801/2,801` matched, `2,156/2,156` `local==server` token parity).
- **Live Seam Fixes (`group-O-code@5894c6d` atop `main@433d772`):**
  1. **OD-002 v2 `_STATE_WRITE_EVENT_KINDS` fix (`failures.py`):** Removed `"state.write"` from `_STATE_WRITE_EVENT_KINDS` (retaining `{"server.saved", "toolkit.installed", "host.mutated", "server.created"}`, `_STATE_WRITE_TOOL_NAMES`, and `state_details["write_order_violation"]`). In OD-002 v2, `kind="state.write"` is routine LangGraph graph-state persistence (`2,248` events across `489` units), not pre-consent host/server mutation; removing it eliminated `131` false `write_before_consent` misclassifications and restored exact counts (`333` failure docs = `310 fail` + `1 incomplete` + `22 pass_with_format_error`, plus `156` clean passes = `489/489`).
  2. **Full structured provenance & repo-relative path hygiene (`failures.py`):** Added `_build_record_evidence_tuple` attaching `event_id`/`scope`/`seq`/`trace_id`/`span_id`/`role` and repo-relative `bundle_ref`/`bundle_sha256` across `primary_judge`, `primary_rb`, `e2e_state`, and `chain` facts (`912/912` facts with evidence, `911/912` with `bundle_ref`+`sha256`, `0` host-absolute paths).
  3. **Bidirectional SRE incident links (`failures.py` + `failures_index.md.j2` + `design_section_9_4_9_5.md.j2`):** Linked `INC-O06-001` (`chain/03` R1 `1200s` `TimeoutError` + forensic SQLite `1421.364s` / `59` sends vs R2 `667.542s` & R3 `796.772s`), `INC-O06-002` (`11/16` frozen v0.5 `orchestrator/report/*` prose-placeholder fixture defect blocking `20/78 = 25.64%` of `judge-orch-report`, proven via `O-04` traces showing `Qwen3.8-27B` refused to fabricate numbers), and `INC-O06-003` (5 live stand campaign operational incidents & controls) bidirectionally and verified them inside `verify_rendered_o07_bundle`.
- **Canon & Design Closure (`group-O-docs`):** Reproducibly populated `docs/design_doc.md` §9.4–9.5 from the verified `O-07` outputs and closed `docs/canon/decisions.md` (`RD-008` closure + Direct User Override `U-P15` PEM-only `/api/operator/traces/{trace_id}` visibility + `O-Hotfix-3` Phoenix `22.3.0` Relay deep-links) and `docs/canon/traceability.md` (full `O-01..O-07` traceability).
- **Verification:** `verify_rendered_o07_bundle` `ok=True` (`333/333` index/file/design doc parity, `912/912` fact parity, `0` link/value/leak errors); independent scan across all `338` generated `.md` files (`0` host-absolute paths, `0` of `8` live stand public IPs, `0` leak findings, `672/672` relative links valid); `ruff check` & `ruff format --check` clean; `mypy` 16 files clean; `pytest pytests/observability/` **`153 passed, 1 skipped`**.

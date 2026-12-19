# Group U — Technical & Contract Decisions

## UD-001 · Package Layout & Export Boundary for `stackhand.app` (U-P1)
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** Cohesive submodules `db.py`, `servers.py`, `journal.py`, `examples.py` re-exported from `stackhand/app/__init__.py`.

## UD-002 · Public Cursor (`public_seq`) vs Technical Journal Sequence (`seq`)
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** Separate contiguous per-scope `seq` (technical journal) and per-session `public_seq` (SSE/archive); archive `events` excludes transient `status` while preserving cursor gaps.

## UD-003 · Fixed-Width UTC Timestamps, Immutable Journal Events & SQLite `ev` View
- **Date:** 2026-12-10 · **Phase:** U-P1 (extended in U-P3)
- **Decision:** Normalize all timezone-aware `ts` values to UTC fixed-width `YYYY-MM-DDTHH:MM:SS.ffffffZ`; record post-reply dispatcher verdicts in `model_dispatch_validations`; expose SQLite `VIEW ev` merging `format_valid`, excluding `is_fixture = 1`, normalizing unknown status to `NULL`, and exposing `series_id` + correlation columns alongside `env, kind, ts, payload`.

## UD-004 · Single Terminal Tool Outcome & Permanent `server_id` Retirement
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** Partial UNIQUE index on `(scope_kind, scope_id, COALESCE(run_id, ''), call_id) WHERE kind IN ('tool.finished', 'tool.rejected') AND call_id IS NOT NULL`; permanent append-only `allocated_server_ids` ledger.

## UD-005 · Dual Card Key Format Alignment with Group A (`CardFields`) & U03 Public API
- **Date:** 2026-12-10 · **Phase:** U-P1
- **Decision:** `CardDraft` accepts both hyphenated (`roles-context.md`) and snake_case (`session-api.md`) keys with `.to_graph_dict()` and `.to_public_dict()`.

## UD-006 · Public API Single-Sourcing with Group A (`A-01`), Real LangGraph `InMemorySaver`, & Lock-Scoped Atomic Transitions (U-P2)
- **Date:** 2026-12-10 · **Phase:** U-P2
- **Decision:** Single-source `CloseReason`, `GraphMode`, `WaitKind`, and `allowed_inputs_for_wait` from `stackhand.agents`; run background tasks on real `langgraph` (`StateGraph`, `InMemorySaver`, `interrupt()`, `Command(resume=...)`) with post-confirm dedicated install node; hold `asyncio.Lock` strictly around fast transitions.

## UD-007 · FastAPI `StreamingResponse` SSE & OpenAPI-Driven TypeScript Client Generation (U-P2)
- **Date:** 2026-12-10 · **Phase:** U-P2
- **Decision:** Implement `GET /sessions/{sid}/events` via `StreamingResponse(..., media_type="text/event-stream")` subscribing queue before backlog read with `Last-Event-ID` priority over `after`; export all REST/error/event schemas into `frontend/openapi.json` -> `openapi-typescript` -> `frontend/src/api/generated.ts` + `types.ts`.

## UD-008 · Client vs Stand Environment Isolation, Loopback Phoenix OTLP, & RD-003 Parameterized GPU Cost (U-P3)
- **Date:** 2026-12-10 · **Phase:** U-P3
- **Decision:** Strictly block tracing/Phoenix/external judge in `env="client"`; isolate `TracerProvider` in `env="eval"` (verified live in `U-P3`, `I-5`, `I-6` Part 1, & `U-P7`); mount `StaticFiles(html=True)` after API routes; parameterize `gpu_hourly_rate_usd=0.50` (RD-003); block `env="client"` in `export_observations_bundle` and validate replayed returns against real Group H `Observation`/`HandleError`.

## UD-009 · Real `H04PreflightChecker`, `LangGraphSessionRunner(recursion_limit=1000)`, & Production React 19 Client Architecture (U-P4)
- **Date:** 2026-12-10 · **Phase:** U-P4
- **Decision:** Wire `H04PreflightChecker` onto `stackhand.handles.ssh.HostReader.preflight`; raise `LangGraphSessionRunner` default `recursion_limit` to `1000`; build production React 19/TS/Vite 6 client strictly over generated OpenAPI types without demo chrome.

## UD-010 · `InstallCommitCoordinator` (`U09`), Strict `InstallReceipt` Validation, RD-005 Timeouts, & Interactive `CardReviewPanel` (`U08`) (U-P5)
- **Date:** 2026-12-10 · **Phase:** U-P5
- **Decision:** Centralize U09 install/reconcile/compensate in `stackhand/app/install.py` with RD-005 defaults (`120 s` install / `60 s` rollback & uninstall), `H04RightsRechecker`, strict `validate_install_receipt`, and `CardReviewPanel.tsx`.

## UD-011 · `ServerDeletionService` (`U10`), Stale-Compensation Guard, & Zero-Restart Outage Recovery (`U11`) (U-P6)
- **Date:** 2026-12-10 · **Phase:** U-P6
- **Decision:** Encapsulate `DELETE /servers/{server_id}` in `ServerDeletionService` (`60 s` RD-005 timeout, per-`server_id` lock, guaranteed SQLite deletion & ID retirement); guard `InstallCommitCoordinator.compensate_install` against retired IDs/foreign IP; harden `SessionManager` for zero-restart recovery after SQLite/engine outages.

## UD-012 · Zero-Mock Production Assembly, CP2 `manifest_version="1"` Seam, Non-Contextvar Stand Span Correlation, & Browser Polish (U-P7)
- **Date:** 2026-12-10 · **Phase:** U-P7
- **Decision:**
  1. Provide `build_production_services` / `create_production_app` (`stackhand/app/production.py`) and `python -m stackhand.app` (`stackhand/app/__main__.py`) wiring ALL 5 groups' real production components with zero mocks by default (default model `stackhand-qwen38-27b:q8` per RD-006; RD-005 `120 s`/`60 s` timeouts; `recursion_limit=1000`; built `frontend/dist` SPA).
  2. Wire `AddGraphDeps(..., manifest_version="1", manifest_spec_factory=...)` directly through `stackhand.handles.manifest_to_install_spec(build_toolkit_manifest(...))` and `ToolkitInstanceMetadata.to_host_runtime_context(...)` so `A-06` + `H-P6` `SystemToolkitInstaller` + `validate_install_receipt` verify all real Telegraf sources (`v="1"`, `kind="metric"`/`"event"`) seamlessly while preserving backward compatibility of existing `U-P5` tests.
  3. Re-export `production.py` symbols from `stackhand/app/__init__.py` via PEP 562 lazy `__getattr__` + `TYPE_CHECKING`, preventing circular imports when `stackhand.agents` is imported before `stackhand.app`.
  4. Use explicit `ActiveTelemetrySpan` handles (`start_model_span`/`start_tool_span`) inside `JournalStore.append` when `env="eval"` so OTel spans correlate cleanly across LangGraph async node boundaries without leaking spans into `env="client"` or unexecuted `model.preflight(sent=False)` / `tool.rejected` events.
  5. Add inline SVG `<link rel="icon">` matching `StackhandLogo` in `frontend/index.html` and `GET /favicon.ico` (`include_in_schema=False`, `200`, OpenAPI byte-identical) in `stackhand/app/api.py`, eliminating browser 404 console warnings observed in live Chromium CP2 testing.
  6. Deliver the Russian Operator Runbook & Pilot Plan in `stackhand/app/OPERATIONS.md` (inside Group U owned paths, untouched `docs/canon/`), programmatically validated for `U-P7-T17` & `U-P7-T18`.
- **Rationale:** Gives engineers and Root's CP3/CP4 acceptance harness a single out-of-the-box production launch command with zero mocks, zero console 404s, verified real OS subprocess crash durability, and complete operational documentation.

## UD-013 · Pure-React Inline `**bold**` Assistant Rendering & Transport-UUID Exclusion in `replay.py` Search (U-P8)
- **Date:** 2026-12-10 · **Phase:** U-P8
- **Decision:**
  1. Render assistant replies (`.an-copy` in both `firstTurn.answers` and `turn.answers`, live and archived) through a dedicated pure-React worst-case $O(N)$ per-line inline bold parser (`frontend/src/components/AssistantText.tsx`: `parseInlineBold`, `renderInlineBold`, `AssistantText`) mapping `**...**` strictly into React `<strong>` text children with **zero `dangerouslySetInnerHTML`** and styling `.an-agent .an-copy strong { font-weight: 600; color: var(--ink); }`. User prompts remain strictly plain text, and single `*` (cron `* * * * *`, bullets, arithmetic), unmatched `**`, and empty `****` pass through verbatim.
  2. Fix the root cause of the ~5–11% `diagnose_turn_divergence` UUID collision flake in `stackhand/app/replay.py`: add `_strip_transport_ids_for_search` exclusively inside `_render_searchable_text` to exclude synthetic transport call IDs (`ollama_local_tool_call_ids`, message `tool_call_id`, and direct `id` on entries in `tool_calls`/`invalid_tool_calls`/`ollama_tool_calls`) when rendering searchable text for `expected_substrings` / `forbidden_substrings`. Leave `DivergenceReport.model_input`, `DivergenceReport.model_output`, and domain `"id"` fields inside tool `args`/content 100% untouched, and tighten `test_u_p7_t16`'s `forbidden_substrings` to `("45 %",)`.
- **Rationale:** Live Chromium `U1–U3` runs showed `Qwen3.8-27B` routinely emphasizing server names (`**web-01**`, `**acc-01**`) in replies; pure React `<strong>` nodes restore scannability with provable XSS immunity. Meanwhile, `decode_ollama_reply` generates random `local-<uuid4().hex>` call IDs on every live Ollama tool call, meaning searching transport IDs affected not only `test_u_p7_t16` but also live `stackhand-eval localize` diagnostics — stripping transport IDs at search-render time eliminates false matches globally without altering any U14 contract.

## UD-014 · Unified `scrub_secret_text` / `materialize_known_hosts`, `api_typecheck.ts` Relocation, `requestJson<T, E>` & `ruff 0.17.6` `BLE001` Boundary Policy (U-P9)
- **Date:** 2026-12-10 · **Phase:** U-P9
- **Decision:**
  1. Centralize hardened secret scrubbing in public `stackhand.app.journal.scrub_secret_text` (PEM block scrubbing + full/stripped/line-by-line `>= 8`-char raw SSH key body scrubbing) and public `stackhand.app.preflight.materialize_known_hosts`, eliminating all 3 duplicate/weaker scrubbers (`preflight.py`, `api.py`, `removal.py`) and private cross-module imports (`install.py`).
  2. Relocate compile-time contract harness `frontend/src/api/typecheck_client.ts` -> `frontend/src/__tests__/api_typecheck.ts` (asserted in `tsc --noEmit --listFiles` via `test_openapi_ts.py` and excluded from `frontend/dist` Vite bundle).
  3. Deduplicate `StackhandApiClient` via private `requestJson<T, E>` + `jsonPostInit` (preserving 100% status/error/404/`AbortError` parity) and merge `_work_reader_from_hooks`/`_add_reader_from_hooks` into `_open_reader_from_hooks`.
  4. Under `.venv/bin/ruff` (`ruff 0.17.6`), `BLE001` (`blind-except`) is enabled by default even under `--isolated`; therefore retain `# noqa: BLE001` (with explanatory comments) on the 11 genuine architectural fault-isolation boundaries (`api.py:572`, `removal.py:290`, `sessions.py:{1175,1189}`, `install.py:{941,1034,1087,1171,1212,1680}`, `telemetry.py:647` where `httpx.InvalidURL` does not subclass `httpx.HTTPError`) while narrowing `test_production_acceptance_u15.py:746` to `(httpx.HTTPError, OSError)`.
- **Rationale:** Hardens SSH private-key redaction uniformly across all API/removal/install/journal error & fallback paths, trims `-425` net production LOC without disturbing stable state/journal architecture or OpenAPI schemas, and preserves 100% green `ruff 0.17.6` hygiene without modifying `pyproject.toml`.

## UD-015 · Eval-Only `/internal/sandbox/{status,reset}`, Public 4-Cache Reset Protocol & Single-Transaction 6-Table Reset (U-P10)
- **Date:** 2026-12-10 · **Phase:** U-P10
- **Decision:**
  1. Register `GET /internal/sandbox/status` and `POST /internal/sandbox/reset` in `stackhand/app/api.py` **strictly when `effective_env == "eval"`** (with `include_in_schema=False` and BEFORE `StaticFiles` mount) so `--env client` natively returns `404` and `frontend/openapi.json` stays 100% byte-identical.
  2. Lock exact contract with Senior S (`S-P1`/`S-P2`): `status` -> `{env, active_session_id, protected_install, server_count}`; `reset` accepts `{ssh_key: SecretStr | None, servers: [...]}` (optional `ssh_key` when `servers=[]` for Stand `I`, optional per-server `ssh_key`, `server_id`, `manifest_version`, `operation_id`, and UTC-normalized `inspected_at: datetime | None`). Pre-validate all U01 rules (`422`) and guard `protected_install` (`409 protected_phase`) before any mutation; serialize concurrent resets/session starts via `SessionManager.reset_guard()` (`409 sandbox_reset_in_progress`).
  3. Clear all 4 in-memory subsystems strictly via public methods (`SessionManager.reset_runtime_state()`, `LangGraphSessionRunner.reset_runtime_state()`, `SystemToolkitInstaller.clear_runtime_state()` from `H-P10`, `SessionBudgetRegistry.clear()` from `A-11` via `ResettableBudgetRegistry` protocol) wired end-to-end in `create_production_app(...)` with zero private `_` access on Groups H or A.
  4. Wipe all 6 SQLite tables in FK-safe order (`feedback_records`, `model_dispatch_validations`, `journal_events`, `servers`, `install_intents`, `allocated_server_ids`) and re-seed requested servers via `ServerRepository` (`create_install_intent_in_session` + `commit_server_from_intent_in_session`) inside ONE `immediate_transaction` (preserving WAL file inode and rolling back atomically on mid-seed failure). Recursively scrub raw secret strings in `_sanitize_request_validation_errors` across nested `servers[*].ssh_key`.
- **Rationale:** Lets Group S (`:8090`) synchronize a running `--env eval` Stackhand instance (`:8000`) cleanly without restarting the process, corrupting WAL files, leaking SSH keys, violating `--env client` isolation, or touching private internals of peer groups.

## UD-016 · `O-01` + `O-03` Request Root Correlation, Idempotency v2, OTel 1.46.1 Env Firewall & Strict Safe Logs (`RD-008` / `OD-002`) (U-P11)
- **Date:** 2026-12-18 · **Phase:** U-P11 (`O-01` + `O-03` Group U)
- **Decision:**
  1. Implement SQLite `SCHEMA_VERSION = 2` (`journal_events` + `request_records` + `request_waits` + idempotent RW-only `ensure_schema(engine)` + v2 `VIEW ev` with `COALESCE(je.sli_excluded, 0) = 0` and strict v2 `model_dispatch_validations` projection) while reading legacy v1 rows as `correlation_status="legacy_uncorrelated"` (`incomplete=True`, zero heuristic stitching).
  2. Enforce `BEGIN IMMEDIATE` idempotency v2 BEFORE `_prepare_telemetry_for_append` and `tool.finished` enrichment (distinguishing `ts_explicit: true/false`, excluding auto-IDs/`observed_at_utc`, preserving first `observed_at_utc` across retries) uniformly across `append`, `record_feedback`, and `record_system_error_safe`.
  3. Decouple explicit `TelemetryParentContext` (passed through `_LiveSession` -> `SessionRuntimeContext.telemetry_parent` -> `JournalStore`) from child event `span_id`; re-key active span maps across all 5 scopes (tool by `(scope_kind, scope_id, run_id or "", call_id)`, model by `(scope_kind, scope_id, model_call_id, attempt_no)`); open request roots with explicit empty `Context()` + `session.id`; wire `langsmith.tracing_context(enabled=False)` in `LangGraphSessionRunner`, injected-`JournalStore` guard in `create_app(env="client")`, and lazy eval-only `stackhand.observability.openinference` (0 imports in `client`).
  4. Close two real OTel SDK `1.46.1` env-leak channels discovered during reconnaissance: instantiate `Resource({...})` directly (not `Resource.create(...)`) and pass `_IsolatedOtlpSession(trust_env=False, redirects=False)` with env OTLP header stripping to `OTLPSpanExporter`.
  5. Route all JSON file logs, fallback logs (without `seq`), `app.started`, and Uvicorn logs (`build_uvicorn_log_config`) through `SafeJsonLoggingFilter` + `SafeLogRecord(strict=True, extra="forbid")` (`stackhand.observability.safe_log`), retaining `SecretScrubbingJsonFormatter` as defense-in-depth, and implement unified `lookup_trace(...) -> TraceLookupReport` over SQLite + JSON logs + Phoenix (`phoenix_client` & `httpx` dual `01c` paths).
  6. Complete Group U's `O-03` contract hooks: `InstallReceiptValidationResult.mandatory_inputs` (`observed=None, new_write=None` when a required source is absent vs `False` when stale), `ServerDeletionService` enriched `server.deleted`, `record_ssh_attempt` -> `Span.add_event("ssh.attempt", ...)`, `close_interrupted_tool_span` (+ auto-close on `session.closed`), `ReplaySentinelCredentials` production `TypeError` guards, and `OPERATIONS.md` §1.4/§2.1 data-governance/archive documentation.
- **Rationale:** Satisfies `O-01-T01..T09` and Group U `O-03` invariants cleanly across all 5 peer groups (`988 passed, 0 failed`), eliminates hidden OTel/LangSmith/OpenInference leakage channels in `client` mode, and unblocks `CP-O1`, `O-04`, and `O-05` with zero OpenAPI drift.

## UD-017 · `O-05` Consistent Read-Only Snapshot Engine, Isolated `/operator` + `/api/operator/*` & Local ECharts SVG (`RD-008` item 4) (U-P12)
- **Date:** 2026-12-18 · **Phase:** U-P12 (`O-05` + CP-O1 Finding 2)
- **Decision:**
  1. Unify SQLite and `O-04`/U14 exported-bundle statistics through a single pure computation engine (`compute_operator_overview_from_events` + `compute_operator_overview_from_bundle`) fed either by a single short SQLite read transaction (`Engine | Connection`, plus `open_readonly_sqlite_engine` with `mode=ro&uri=true` & `PRAGMA query_only=ON` without WAL/schema writes) or by `O-04` strict v2 / `ObservationsBundle` JSON files — guaranteeing bit-for-bit `O-05-T12` parity.
  2. Enforce all `05.1`–`05.6` strictness rules: whole-task/session contamination scan before `VIEW ev`, `observed_at_utc` `[from, to)` slicing, strict v2 `model_dispatch_validations` (zero `COALESCE`/tool fallback), `LEFT JOIN` physical send denominators for TTFT & single-source GPU cost (`$0.50/h` RD-003, zero `session.closed` double-count, visible partial lower bound), pre-join tool aggregation by `(scope_kind, scope_id, run_id, call_id)`, deduplicated escalations, R-7 steps/latencies with unrounded `>= p95` tail exemplars, and strictly monotonic latencies.
  3. Expose `/api/operator/{overview,requests,traces/{trace_id}}` (`stackhand/app/operator_api.py`) and SPA `/operator` with strict `ConfigDict(extra="forbid")` Pydantic `response_model`, `Cache-Control: no-store`, and `include_in_schema=False` so user-chat `frontend/openapi.json` stays 100% byte-identical and isolated from operator telemetry; lazy-split `<OperatorDashboardApp />` on `/operator` using tree-shaken local `echarts/core` + `SVGRenderer` (zero CDN, zero `trace_id` on axis labels).
  4. Close CP-O1 Finding 2 (`O-03 #1` / `O-03-T13`) by forwarding `turn_id` -> `stackhand.turn_id` on TOOL spans and writing terminal `stackhand.event_id` on finished `tool`, `model`, `turn`, `agent`, and `request` spans.
- **Rationale:** Gives operators instant drill-down from any SLI/P95 tail exemplar to the exact SQLite step & verified Phoenix span (in `eval`) with zero network calls in `client`, zero chat contamination, zero bundle bloat in user chat, and 100% `O-05-T01..T12` + full-repo (`1345 passed`, `53/53` Vitest) verification.

## UD-018 · Exact `ReplayToolRecord.wire_str` Preservation & Distinct `install_operation_id != preflight_operation_id` (`U-P13`)
- **Date:** 2026-12-18 · **Phase:** U-P13 (CP-O1 Findings 4 & 5 + `/operator` P95 polish)
- **Decision:**
  1. Extend `ReplayToolRecord` (`stackhand/app/journal.py`) with `wire_str: str | None = None`, extract `payload.get("wire_str")` in `extract_replay_tool_record()`, and return `self.wire_str` verbatim from `wire_content()` (preserving exact pre-canonicalization key order & bytes equal to `ToolMessage.content` for `O-03-T12`/`04.4`, falling back to `json.dumps` only on legacy v1 rows without `wire_str`).
  2. Enforce `O-01.md:16` in `SessionManager.create_session(mode="add")` & `SessionRuntimeContext` (`sessions.py`, `graph_adapter.py`, aligned 1-to-1 with Group A `A-14`): keep `preflight_operation_id = admission.operation_id` (and `session.opened` link per `journal.md:5`) while minting a distinct `install_operation_id = f"op-install-{uuid4().hex}"` (`!= preflight_operation_id`) for `request_records.operation_id`, `SessionRuntimeContext.operation_id`, `initial_state["operation_id"]`, `TransportCredentials.operation_id`, and `InstallIntent.operation_id`.
  3. Set `position: "insideEndTop"` on `P95` `markLine.label` in both `/operator` ECharts SVG charts (`OperatorDashboardApp.tsx`) so labels never clip at the right plot boundary.
- **Rationale:** Closes the last two CP-O1 contract findings (`O-01-T02` and `O-03-T12`) cleanly across `stackhand/app/` and fixes the sole Chromium visual clipping detail on `/operator`.

## UD-019 · Full-Page `/operator/traces/<trace_id>`, Single-Source Russian Enum Legends & Phoenix `22.3.0` Relay Global ID Deep-Links (`U-P14`)
- **Date:** 2026-12-19 · **Phase:** U-P14
- **Decision:**
  1. Replace the narrow `.op-drawer` slide-over with a full-width (`max-width: 1600px`) Trace Detail Page at `/operator/traces/<trace_id>` (`routing.ts`, `OperatorTraceDetailView.tsx`) using `pushState`/`popstate`, `← Назад к сводке`, and `Escape` navigation while preserving overview filters/snapshot.
  2. Centralize all operator `path` and `outcome` Russian explanations in `frontend/src/operator/enums.ts` so BOTH the visible grouped Enum Legend cards above the Requests and Trace Chronology tables AND the semantic color-coded table pills (`EnumBadges.tsx`) stay 100% consistent.
  3. Wire `stackhand/app/operator_api.py` (eval-only lazy import of `stackhand.observability.phoenix`) onto `resolve_phoenix_project_node_id`, `PhoenixFetchResult.span_node_ids`, and `build_phoenix_trace_url`: emit ONLY Relay Global ID URLs (`/projects/{project_node_id}/traces/{trace_id}` + `?selectedSpanNodeId={span_node_id}`), fall back to `phoenix_url` (never `?selectedSpanId=`) when a span lacks a Relay ID, and emit `None` (never `/projects/default/...`) when `/v1/projects` is unavailable.
- **Rationale:** Eliminates horizontal scrolling on desktop trace tables, makes all internal workflow enums immediately legible to operators/testers, and guarantees 100% working Arize Phoenix `22.3.0` deep-links (verified live on `UHJvamVjdDox` & `U3BhbjoxMjg5MA==`).

## UD-020 · Tester-Grade Unredacted `/operator/traces/<trace_id>` Inspector with PEM-Only Scrubbing (Direct User Override, `U-P15`)
- **Date:** 2026-12-19 · **Phase:** U-P15
- **Authority:** Direct Owner/User override relayed via Root Agent (`2026-12-19`).
- **Decision:**
  1. Scope targeted PEM-only scrubbing (`_scrub_private_keys_only`: redacting raw `-----BEGIN ... PRIVATE KEY-----` blocks and key-material fields `ssh_key`/`conn-ssh-key`/`private_key`/`phoenix_api_key`) strictly to `GET /api/operator/traces/{trace_id}`, exposing unredacted `thinking`, `model_output`, `model_input_messages`, `tool_args`, `tool_result`, `tool_wire_str`, `tool_error`, `first_problem` (including joined `model_dispatch_validations.first_problem`), `message_kind`/`message_content`, `raw_payload`, and `task_digest` (`OperatorTaskDigestResponse`), while keeping `/api/operator/overview`, `/api/operator/requests`, JSON logs, OTel spans, and `/` chat strictly minimized.
  2. Default the `/operator/traces/<trace_id>` chronology table to **«Ключевые шаги (N)»** (hiding `state.read`/`state.write`/`status` chatter until toggled to **«Все события (M)»**), add 1-click tester category chips (`Все`, `Модель (LLM)`, `Ручки и SSH`, `Сообщения`, `Ошибки и отказы (K)`), role filter, **«Развернуть все детали» / «Свернуть все»**, inline action/args previews, collapsible **«Суть задачи: Вход → Ответ / Карточка»** digest card, and full-width expandable step inspector panels (with `system` prompt messages collapsed by default and zero `dangerouslySetInnerHTML`).
- **Rationale:** Gives testers and operators complete 1-screen visibility into every failure pattern (format retries, tool args/results, model `thinking`, prompt context, server cards, and Phoenix spans) without losing SSH private-key protection or contaminating user chat/overview endpoints.

## UD-021 · Live Chromium Visual & Tester-UX Polish on `/operator` & `/operator/traces/<id>` (`U-P16`)
- **Date:** 2026-12-19 · **Phase:** U-P16
- **Decision:**
  1. Never break technical enum codes mid-word (`.op-enum-code { white-space: nowrap; word-break: normal; overflow-wrap: normal; }`) and lay out the Trace Detail KPI strip as a balanced `4×2` grid (`repeat(4, minmax(0, 1fr))`, responsive `2×4` `< 900px`, `1fr` `< 560px`).
  2. Keep compact Overview KPI badges (`н/д`) non-breaking and widen the Requests table search input (`width: 320px; min-width: 280px;` desktop; `flex: 1 1 260px` narrow) so placeholders never clip.
  3. Collapse earlier card revisions in multi-card `add` traces into native `<details>` strips (`Ревизия #1 — <server_name>`, etc.) while keeping the latest revision expanded directly (`Актуальная ревизия (#N)`), and provide an optional `Свернуть справку` / `Показать справку` toggle on `<TraceEnumLegend />` (expanded by default).
  4. Resolve `model.finished`/`model.attempt.finished` rows with `status/outcome="ok"` AND `format_valid === false` via `resolveStepOutcomeMeta` to an amber warning pill (`ok · формат ✗`, tooltip preserving `status=ok`, HTTP code & `format_valid=false`) so format failures are never visually confused with green success.
- **Rationale:** Directly closes all 4 visual/UX micro-defects observed on live `1440×900` & `1280×800` Chromium screenshots of real `O-06` traces while preserving `docOverflow=0` and `63/63` Vitest passes.

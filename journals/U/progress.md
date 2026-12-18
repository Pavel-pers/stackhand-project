# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `12dcc19` (includes `U-P1..U-P11`, `A-01..A-13`, `H-P1..H-P14`, `I-1..I-12`, `E-F01..E-F14`, `S-P1..S-P5`, `O-01`/`O-04` Part 1/`O-07`)

## Current Status
- **ALL GROUP U PHASES (`U-P1` .. `U-P12` / `O-01`, `O-03` U, `O-05`) COMPLETE!**
- **Wave `U-P12` (`O-05` Metrics/SLI Engine, Read-Only Operator API, Local Apache ECharts SVG Dashboard & CP-O1 Span Links):** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `5fc85a31b1877328e781cf3f31da32909e9addf3` (`5fc85a3`, merged on `main@0a4c91a`, conflict-free with `main@12dcc19`)

## Completed Phases

### Phase `U-P1` — Server Records, Technical Journal & Public Chat History (`U01`, `U02`, `U05`)
- **Merged on `main`:** `4f3fd0e` (code `867e927`, docs `5eb067b`; `U-P1-T01..T12` PASS).

### Phase `U-P2` — Public REST/SSE API, Background Sessions & OpenAPI→TS Client Types (`U03`, `U04`)
- **Merged on `main`:** `dc498df` (code `64e5569`, docs `ec07aae`; `U-P2-T01..T16` PASS).

### Phase `U-P3` — Two Environments, OTel→Phoenix Telemetry, SLI/Resource Metrics & Offline Replay (`U12`, `U13`, `U14`)
- **Merged on `main`:** `de44c12` (code `0c3d11d`, docs `0f32388`; `U-P3-T01..T11` + live Phoenix OTLP smoke PASS; `I-5` verified 12/12 live L40 Ollama attempts indexed in Phoenix; `I-6` Part 1 verified bit-for-bit R-7 & GPU-cost parity).

### Phase `U-P4` — React/TS/Vite Workspace Chat, Servers, Add Form & Real `H04` Preflight (`U06`, `U07`)
- **Merged on `main`:** `4c7c1b8` (code `fdb92d2`, docs `ee50509`; `U-P4-T01..T13` PASS).

### Phase `U-P5` — Card Consent UI (`U08`) & Atomic Install/Commit/Reconciliation (`U09`)
- **Merged on `main`:** `8d5f9e1` (code `0d8da7a`, docs `fa18ab4`; `U-P5-T01..T14` + `T15` sim PASS; RD-005 `120 s`/`60 s` timeouts locked).

### Phase `U-P6` — Server Deletion, Re-Add (`U10`) & Complete §2.2 Public Outcomes (`U11`)
- **Merged on `main`:** merged onto `main` (`e8e31d0`, `372a590`; `U-P6-T01..T18` PASS; 101 `pytests/app` + 28 Vitest).

### Phase `U-P7` — Production Assembly, Full U15 Acceptance & Operator Runbook / Pilot Guide (`U15`)
- **Merged on `main`:** code `1105682`, docs `afdce1b` (`U-P7-T01..T18` PASS; `create_production_app`, `python -m stackhand.app`, `stackhand/app/OPERATIONS.md`, live Phoenix trace `ad5f6d88...`, `SIGKILL` subprocess durability, `/favicon.ico` 200).

### Phase `U-P8` — Live Chromium UX Inline `**bold**` Rendering & `replay.py` / `test_u_p7_t16` UUID Flake Fix
- **Merged on `main`:** code `5b01f77`, docs `ddd9ea4` (`AssistantText.tsx` safe pure-React `**bold**` renderer, `replay.py` `_strip_transport_ids_for_search`, 45/45 Vitest, 50/50 stress check on `test_u_p7_t16`).

### Phase `U-P9` — Audit-Driven Surgical Refactoring & Code Cleanliness
- **Merged on `main`:** code `4639f06`, docs `a2cc660` (`-425` net production LOC, unified `scrub_secret_text` + `materialize_known_hosts`, `api_typecheck.ts` relocation, `requestJson<T, E>`, 48/48 Vitest, 123/123 `pytests/app`).

### Wave `U-P10` — Eval-Only Internal Sandbox Status & Atomic Reset Endpoints (Prerequisite for Group S `S-P2`)
- **Merged on `main`:** code `f37ac88`, docs `827fe3c` (`GET /internal/sandbox/status`, `POST /internal/sandbox/reset`, all 4 public cache resets, 30 new tests, OpenAPI byte-identical).

### Wave `U-P11` (`O-01` + `O-03` Group U) — Request Root Correlation, Dual Clocks, Safe JSON Logs, OTel Firewall, Trace Lookup & `O-03` App Hooks (`RD-008` / `OD-002`)
- **Merged on `main`:** `6a185f3` (code `88f5935`, docs `b7046ea`; `O-01-T01..T09` + `O-03` U PASS; `988 passed, 0 failed` across 5 groups).

### Wave `U-P12` (`O-05` + CP-O1 Finding 2) — Request/Session SLI Engine, Read-Only Operator API, Local Apache ECharts SVG Dashboard & Terminal Span Links
- **Code commit (`group-U-code`):** `5fc85a3` (merged on `main@0a4c91a`, conflict-free with `main@12dcc19`; strictly `stackhand/app/`, `frontend/src/`, `pytests/app/`; `frontend/openapi.json`, `generated.ts`, `package*.json`, `App.tsx` untouched)
- **Delivered:**
  - **Consistent Read-Only Snapshot & Pure Metrics Engine (`stackhand/app/{db,metrics,replay}.py`):**
    - `open_readonly_sqlite_engine(db_path)` (`mode=ro&uri=true`, `PRAGMA query_only = ON`, zero WAL/schema side effects).
    - `Engine | Connection` single-transaction snapshot support on `compute_sli_report`, `compute_latency_stats`, `compute_resource_stats`, `compute_operator_overview`, and `list_operator_requests`.
    - Shared pure `compute_operator_overview_from_events(...)` and `compute_operator_overview_from_bundle(...)` (1-to-1 compatible with Group O's `O-04` strict v2 bundle, `VerifiedReplayBundle`, and U14 `ObservationsBundle`): whole-task/session contamination exclusion before `VIEW ev`, strict `observed_at_utc` `[from, to)` slicing, strict v2 `model_dispatch_validations` (0 `COALESCE`/tool fallback) with overlapping `fmt_json`/`fmt_schema` failures, `LEFT JOIN` physical send denominators for TTFT (R-7 ms, never substituting full latency) & single-source GPU cost (`RD-003` `$0.50/h`, zero `session.closed` double-count, visible lower bound on partial coverage), pre-join tool aggregation by `(scope_kind, scope_id, run_id, call_id)` (incl. `O-03-T11` interrupted `delegate`), deduplicated work escalations/rejects & separate `add` `deny` denominator, R-7 step stats & unrounded `>= p95` tail exemplars, and strictly monotonic latencies (`duration_ns`, `wait_ns`, sender `minimal_e2e_ns <= 120s`).
    - Backward-compatible `ObservationsBundle` optional fields (`dispatch_validations`, `request_records`, `request_waits`).
  - **Read-Only Operator API (`stackhand/app/operator_api.py` + `api.py` + `__init__.py`):**
    - Strict Pydantic v2 `response_model` (`extra="forbid"`), `Cache-Control: no-store`, `include_in_schema=False`: `GET /api/operator/overview`, `GET /api/operator/requests`, `GET /api/operator/traces/{trace_id}` (reusing `lookup_trace` + `stackhand.observability.phoenix` with `trust_env=False`, `follow_redirects=False` in `eval`; local-only with zero outbound requests in `client`), plus `GET /operator` / `GET /operator/{subpath:path}` SPA routes before `StaticFiles`.
  - **Isolated Local Read-Only Operator Dashboard (`frontend/src/operator/` + `frontend/src/main.tsx`):**
    - Pathname-isolated lazy `<OperatorDashboardApp />` on `/operator` (`/` renders `<App />` untouched); tree-shaken local `echarts/core` + `SVGRenderer` (`EChartSvg.tsx`, zero CDN URLs in `frontend/dist/`, clean `ResizeObserver`/`dispose()`, `params.data` click -> trace drill-down without `trace_id` on axis labels); SLI cards (`н/д` + coverage/gap reasons), 3 interactive SVG charts, sortable/filterable requests table (display-only filtering), trace drill-down drawer, and explicit snapshot Refresh button.
  - **CP-O1 Finding 2 (`O-03 #1` / `O-03-T13`):** Added `turn_id: str | None = None` (`stackhand.turn_id`) to `TelemetryRecorder.start_tool_span`, forwarded `norm.turn_id` in `JournalStore._prepare_telemetry_for_new_event`, and wrote terminal `"stackhand.event_id": event_id` in `_finalize_telemetry_after_append` across finished `tool`, `model`, `turn`, `agent`, and `request` spans.
  - **Tests:** `pytests/app/test_o05_metrics_dashboard.py` (13 tests: `O-05-T01..T12` + CP-O1 span links) + `frontend/src/__tests__/operator_dashboard.test.tsx` (5 tests).
- **Verified checks on `5fc85a3` (ALL PASS):**
  - `ruff check stackhand/app pytests/app`: `All checks passed!`; `mypy stackhand/app pytests/app`: `Success: no issues found in 41 source files`.
  - `pytest pytests/app -v`: **`175 passed, 1 skipped`** (0 failed); full repo `pytest pytests -q`: **`1345 passed, 6 skipped, 0 failed`**.
  - Frontend: `tsc --noEmit` 0 errors, `npm run build` 0 errors (`OperatorDashboardApp` code-split into separate chunk, `ZERO_CDN_URLS` in `frontend/dist/`), `vitest run` **`8 files / 53 passed (53)`**.

## Complete Phase Roadmap
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | All T01–T12 PASS |
| U-P2 | U03, U04 | **Merged** | `64e5569` | `ec07aae` | All T01–T16 PASS |
| U-P3 | U12, U13, U14 | **Merged** | `0c3d11d` | `0f32388` | T01–T11 + live Phoenix smoke PASS |
| U-P4 | U06, U07 | **Merged** | `fdb92d2` | `ee50509` | All T01–T13 PASS |
| U-P5 | U08, U09 | **Merged** | `0d8da7a` | `fa18ab4` | T01–T14 + T15 sim PASS |
| U-P6 | U10, U11 | **Merged** | `e8e31d0` | `372a590` | All T01–T18 PASS |
| U-P7 | U15 | **Merged** | `1105682` | `afdce1b` | All T01–T18 PASS; zero-mock production app + runbook |
| U-P8 | UX `**bold**` & `replay.py` flake | **Merged** | `5b01f77` | `ddd9ea4` | 45/45 Vitest, 50/50 stress, 905 passed full pytest |
| U-P9 | Audit refactor & cleanliness | **Merged** | `4639f06` | `a2cc660` | 48/48 Vitest, 123/123 `pytests/app`, 927 passed full pytest |
| U-P10 | Eval-only sandbox status & reset | **Merged** | `f37ac88` | `827fe3c` | 30 new tests, 153/153 `pytests/app`, OpenAPI byte-identical |
| U-P11 | `O-01` + `O-03` Group U (`RD-008` / `OD-002`) | **Merged** | `88f5935` | `b7046ea` | `O-01-T01..T09` + `O-03` U PASS; `988 passed, 0 failed` |
| U-P12 | `O-05` SLI/Dashboard + CP-O1 span links | **Complete (pending Root merge)** | `5fc85a3` | *(this commit)* | `O-05-T01..T12` + CP-O1 PASS; `1345 passed` full pytest, 53/53 Vitest, 0 CDN |

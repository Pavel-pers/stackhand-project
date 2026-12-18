# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `83fa4ab` (includes `U-P1..U-P10`, `A-01..A-12`, `H-P1..H-P14`, `I-1..I-11`, `E-F01..E-F13`, `S-P1..S-P5`, `O-01` helpers & `O-07` generator)

## Current Status
- **ALL GROUP U PHASES (`U-P1` .. `U-P11` / `O-01` + `O-03` Group U) COMPLETE!**
- **Wave `U-P11` (`O-01` Request Correlation, Dual Clocks, Safe Logs, Trace Lookup + `O-03` Group U):** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `88f593544c0b92f90465947720cbc2bb80a82b72` (`88f5935`, cleanly merged with `main@83fa4ab`)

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
- **Code commit (`group-U-code`):** `88f5935` (`8f9cf71` + merge `bd41857` with `main@83fa4ab` + `install.py` absent-source `new_write=None` fix)
- **Delivered (strictly `stackhand/app/` + `pytests/app/`, 0 bytes changed in `frontend/`):**
  - **SQLite v2 & `VIEW ev` (`db.py`, `journal.py`, `replay.py`):** Bumped `SCHEMA_VERSION = 2` (`OBSERVABILITY_SCHEMA_VERSION`), added 9 v2 columns on `journal_events` (`request_id`, `parent_span_id`, `trace_mode`, `observed_at_utc`, `clock_source`, `duration_ns`, `duration_reason`, `content_hash_version`, `sli_excluded`), new `request_records` and `request_waits` tables, idempotent `ensure_schema(engine)` (refusing `mode=ro`), v2 `VIEW ev` (`COALESCE(je.sli_excluded, 0) = 0`, strict v2 `mdv` projection), and 7 new `OD-002` event kinds (23 total: `request.started`, `request.finished`, `turn.started`, `turn.finished`, `state.read`, `state.write`, `ssh.attempt`).
  - **Idempotency v2, Explicit Parent Context & Re-keyed Spans (`journal.py`, `telemetry.py`):** Checked `event_id` + v2 semantic fingerprint (distinguishing `ts_explicit: true/false`, excluding auto-IDs/`observed_at_utc`) inside `BEGIN IMMEDIATE` BEFORE `_prepare_telemetry_for_append` & `tool.finished` enrichment (uniform across `append`, `record_feedback`, `record_system_error_safe`); decoupled `TelemetryParentContext` from child `span_id`; re-keyed all 5 active span registries (tool by `(scope_kind, scope_id, run_id or "", call_id)`, model by `(scope_kind, scope_id, model_call_id, attempt_no)`); added locked Group A peer methods (`record_turn_*`, `record_state_*`, `record_ssh_attempt`, `close_interrupted_tool_span`), `open_technical_request` (`O-01-T09`), `record_minimal_e2e_measurement`, and `reset_runtime_state`.
  - **OTel `1.46.1` Env Firewall, Client Isolation & Eval-Only OpenInference (`telemetry.py`, `graph_adapter.py`, `api.py`, `sessions.py`):** Switched to `Resource({...})`, `_IsolatedOtlpSession(trust_env=False, redirects=False)` with env OTLP header stripping, explicit empty `Context()` for request roots + `session.id`, `langsmith.tracing_context(enabled=False)` around `LangGraphSessionRunner.start`/`resume`, injected `JournalStore` guard in `create_app(env="client")`, lazy eval-only `stackhand.observability.openinference` (`LLM`/`TOOL`/`CHAIN`/`AGENT` attributes, zero import in `client`), exact `work`/`add`/Stop/replace/wait/feedback request lifecycle & single-process `time.monotonic_ns()` durations.
  - **Strict Safe JSON Logs, Uvicorn Logging & Trace Lookup (`config.py`, `__main__.py`, `telemetry.py`, `removal.py`, `OPERATIONS.md`):** Wired `SafeJsonLoggingFilter` + `SafeJsonPassthroughFormatter` + `SafeLogRecord(strict=True, extra="forbid")` across app JSON file logs, fallback logs (without `seq`), `app.started`, and `build_uvicorn_log_config(...)`; implemented `lookup_trace(...) -> TraceLookupReport` combining SQLite + JSON logs + Phoenix (`phoenix_client` + `httpx` dual `01c` paths, `trust_env=False`, `follow_redirects=False`); added `InstallReceiptValidationResult.mandatory_inputs`, enriched `server.deleted`, `ReplaySentinelCredentials` production guards (`servers.py`, `preflight.py`, `install.py`), and `OPERATIONS.md` §1.4/§2.1 data-governance & archive boundaries.
  - **Tests (`pytests/app/test_o01_observability.py` + 10 updated app suites):** Full coverage of `O-01-T01..T09` + Group U `O-03` checks.
- **Verified checks on `88f5935` (ALL PASS):**
  - `ruff check stackhand/app pytests/app`: `All checks passed!`; `mypy stackhand/app pytests/app`: `Success: no issues found in 39 source files`.
  - `pytest pytests/app pytests/agents pytests/observability pytests/handles pytests/inference -q`: **`988 passed, 5 skipped, 0 failed`** (incl. `162 passed, 1 skipped` in `pytests/app` — offline Phoenix tunnel skip — and 100% of Group A `A-12` `test_observability_o02_o03.py` & `test_row11c`!).
  - `python -m stackhand.app.examples`: PASS; `git diff frontend/`: empty (0 bytes).
  - *Cross-group note:* `pytests/eval` has 1 pre-O-01 line at `stackhand/eval/system_suite.py:3984` (`r.get("cause")` on `system.error.fallback`), already coordinated with Senior E for `E-F14` (`bool(r.get("reason_code") or r.get("cause"))`).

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
| U-P11 | `O-01` + `O-03` Group U (`RD-008` / `OD-002`) | **Complete (pending Root merge)** | `88f5935` | *(this commit)* | `O-01-T01..T09` + `O-03` U PASS; `988 passed, 0 failed` across 5 groups; ruff+mypy clean |

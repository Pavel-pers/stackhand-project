# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `94c0d4d` (includes `U-P1..U-P12`, `A-01..A-13`, `H-P1..H-P14`, `I-1..I-12`, `E-F01..E-F14`, `S-P1..S-P5`, `O-01`/`O-04` Part 1/`O-07`)

## Current Status
- **ALL GROUP U PHASES (`U-P1` .. `U-P13`) COMPLETE!**
- **Wave `U-P13` (CP-O1 Findings 4 & 5 + `/operator` P95 Label Polish):** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `19e0ef757c99685296cbe4df998fa6780df08596` (`19e0ef7`, fast-forward on `main@94c0d4d`)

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
- **Merged on `main`:** `94c0d4d` (code `5fc85a3`, docs `98b2467`; `O-05-T01..T12` + CP-O1 Finding 2 PASS; `1345 passed` full pytest, 53/53 Vitest, 0 CDN).

### Wave `U-P13` (CP-O1 Findings 4 & 5 + `/operator` P95 Label Polish)
- **Code commit (`group-U-code`):** `19e0ef7` (direct fast-forward on `main@94c0d4d`, strictly `stackhand/app/`, `frontend/src/operator/`, `pytests/app/`)
- **Delivered:**
  - **Finding 5 (`O-03-T12` / `04.4`, `stackhand/app/journal.py`):** Added `wire_str: str | None = None` to `ReplayToolRecord`, extracted `payload.get("wire_str")` in `extract_replay_tool_record()`, and returned `self.wire_str` verbatim in `wire_content()` when non-`None` (keeping legacy v1 `json.dumps` fallback).
  - **Finding 4 (`O-01-T02` / `OD-002`, `stackhand/app/{sessions,graph_adapter}.py`):** Added `preflight_operation_id: str | None = None` to `SessionRuntimeContext`, `_AddState`, `make_default_add_initial_state`, and `_LiveSession`; in `SessionManager.create_session(mode="add")`, kept `preflight_operation_id = admission.operation_id` (and `session.opened` link per `journal.md:5`) while minting distinct `install_operation_id = f"op-install-{uuid4().hex}"` (`!= preflight_operation_id`) for `request_records.operation_id`, `SessionRuntimeContext.operation_id`, `initial_state["operation_id"]`, `TransportCredentials.operation_id`, and `InstallIntent.operation_id` (1-to-1 aligned with Senior A `A-14`).
  - **Chromium `/operator` Polish (`frontend/src/operator/OperatorDashboardApp.tsx`):** Added `position: "insideEndTop"` on `P95` `markLine.label` in both Chart 1 and Chart 2 so `P95` never clips at the right SVG edge.
  - **Tests (`pytests/app/{test_o01_observability,test_install_u09}.py`):** Added `test_o03_t12_replay_tool_record_preserves_exact_wire_str_and_legacy_fallback` and `test_o01_t02_add_session_runtime_context_initial_state_and_intent_distinct_from_preflight`; updated `test_o01_t02_*` and 2 legacy assertions in `test_install_u09.py`.
- **Verified checks on `19e0ef7` (ALL PASS in Group U + O + I + E):**
  - `ruff check stackhand/app pytests/app`: `All checks passed!`; `mypy stackhand/app pytests/app`: `Success: no issues found in 41 source files`.
  - `pytest pytests/app pytests/observability`: **`245 passed, 1 skipped`** (0 failed); `pytests/inference` + `pytests/eval`: 100% PASS.
  - Frontend: `tsc --noEmit` 0 errors, `npm run build` 0 errors (`1.50s`), `vitest run` **`8 files / 53 passed (53)`**; `python -m stackhand.app.examples`: PASS.
  - *Cross-group test sync flagged:* 19 pre-existing assertions in `pytests/agents/` (5 files) and 1 in `pytests/handles/test_acceptance_h15.py:1763` hardcoded the old `InstallIntent.operation_id == admission.operation_id` assumption; exact lists sent to Seniors A (`A-14`) & H and Root.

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
| U-P12 | `O-05` SLI/Dashboard + CP-O1 span links | **Merged** | `5fc85a3` | `98b2467` | `O-05-T01..T12` + CP-O1 PASS; `1345 passed` full pytest, 53/53 Vitest |
| U-P13 | CP-O1 Findings 4 & 5 + `/operator` P95 polish | **Complete (pending Root merge)** | `19e0ef7` | *(this commit)* | `wire_str` exact replay, distinct `install_operation_id != preflight_operation_id`, `insideEndTop` |

# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `3a6c8c9` (includes `U-P1..U-P15`, `A-01..A-14`, `H-P1..H-P14`, `I-1..I-12`, `E-F01..E-F19`, `S-P1..S-P5`, `O-01..O-07` + `O-Hotfix-3`/`4`)

## Current Status
- **Wave `U-P16` (Live Chromium Visual & Tester-UX Polish on `/operator` & `/operator/traces/<id>`):** **Complete & awaiting Root merge into `main`!**
- **`group-U-code` HEAD:** `8be335233df26e6452e674baa186bf9598858ed0` (`8be3352`, direct fast-forward on `main@3a6c8c9`)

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
- **Merged on `main`:** `effe3bf` (code `19e0ef7`, docs `65071d9`; `ReplayToolRecord.wire_str`, distinct `install_operation_id != preflight_operation_id`, `/operator` P95 `insideEndTop`).

### Wave `U-P14` + Wave `U-P15` — Full-Page `/operator/traces/<id>`, Enum Legends, Phoenix `22.3.0` Relay Deep-Links & Full Tester-Grade Trace Inspector
- **Merged on `main`:** `ad38301` (code `e326e47` + `9ea65b0`, docs `2917338` + `ca30e62`; `O-Hotfix-4` synced `test_cp_o2_acceptance.py` on `main@3a6c8c9`).

### Wave `U-P16` — Live Chromium Visual & Tester-UX Polish (`frontend/src/operator/`)
- **Code commit (`group-U-code`):** `8be3352` (direct fast-forward on `main@3a6c8c9`; strictly 6 files in `frontend/src/operator/` + `frontend/src/__tests__/operator_dashboard.test.tsx`)
- **Delivered (4 fixes from Root's live `1440×900` & `1280×800` Chromium screenshots):**
  1. **No mid-word enum code splits & 4×2 KPI strip (`operator.css`):** Added `white-space: nowrap; word-break: normal; overflow-wrap: normal;` on `.op-enum-code` (`white-space: nowrap;` on `.op-enum-ru`) and switched `.op-trace-kpi-grid` from cramped 8 columns to `repeat(4, minmax(0, 1fr))` desktop (`repeat(2, minmax(0, 1fr))` `< 900px`, `1fr` `< 560px`).
  2. **Non-breaking `н/д` Overview chip & wider Requests search input (`OperatorDashboardApp.tsx`, `operator.css`):** Added `white-space: nowrap; flex-shrink: 0;` on `.op-badge-ok`/`.op-badge-fail`/`.op-badge-na`, `.op-nowrap` + `\u00A0` on `Мин. путь ≤ 120 с: н/д`, and widened `.op-table-search-input` (`width: 320px; min-width: 280px;` desktop, `flex: 1 1 260px` narrow) so the placeholder never clips.
  3. **Multi-card «Суть задачи» ergonomics & collapsible `<TraceEnumLegend />` (`OperatorTraceDetailView.tsx`, `EnumBadges.tsx`, `operator.css`):** When `cards_shown.length > 1`, latest revision renders expanded directly (`Актуальная ревизия (#N)`) while earlier revisions collapse cleanly into `<details>` strips (`Ревизия #1 — <server_name>`, etc.); `<TraceEnumLegend />` stays expanded by default (`aria-expanded="true"`) with an optional `Свернуть справку` / `Показать справку` toggle button.
  4. **Amber `ok · формат ✗` pill on `model.finished` format failures (`enums.ts`, `EnumBadges.tsx`, `OperatorTraceDetailView.tsx`):** Added `resolveStepOutcomeMeta` so `model.finished`/`model.attempt.finished` with `status/outcome="ok"` AND `format_valid === false` renders amber `.op-enum-tone-warn` (`ok` + `формат ✗`, full tooltip retaining `status=ok`, HTTP status & `format_valid=false`) instead of bright green `ok успех`.
- **Verified checks on `8be3352`:**
  - `tsc --noEmit`: 0 errors; `vitest run`: **`8 files / 63 passed (63)`** (`15/15` in `operator_dashboard.test.tsx` incl. 4 dedicated `U-P16` Fix 1–4 tests); `npm run build` (`vite build`): `✓ built in 1.34s` (`CLEAN: zero CDN URLs`, `CLEAN: zero dangerouslySetInnerHTML`).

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
| U-P13 | CP-O1 Findings 4 & 5 + `/operator` P95 polish | **Merged** | `19e0ef7` | `65071d9` | `wire_str` exact replay, distinct `install_operation_id`, `insideEndTop` |
| U-P14 | Full-page `/operator/traces/<id>`, enum legends & Phoenix 22.3.0 Relay deep-links | **Merged** | `e326e47` | `2917338` | 179/179 `pytests/app`, 57/57 Vitest, live Phoenix `22.3.0` verified |
| U-P15 | Tester-grade `/operator/traces/<id>` inspector (`thinking`/`args`/`result`/`task_digest`) | **Merged** | `9ea65b0` | `ca30e62` | 180/180 `pytests/app`, 59/59 Vitest, `1,412 passed`, PEM-only scrub |
| U-P16 | Live Chromium visual & tester-UX polish (`4×2` KPI, nowrap, `<details>`, amber pill) | **Complete (pending Root merge)** | `8be3352` | *(this commit)* | 63/63 Vitest, `vite build` 1.34s, 0 CDN, 0 XSS |

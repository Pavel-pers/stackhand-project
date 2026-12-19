# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `e437698` (includes `U-P1..U-P13`, `A-01..A-14`, `H-P1..H-P14`, `I-1..I-12`, `E-F01..E-F19`, `S-P1..S-P5`, `O-01..O-07` + `O-Hotfix-3`)

## Current Status
- **Wave `U-P14` + Wave `U-P15` (Full-Page Operator Trace Detail View, Visible Enum Legends, Phoenix `22.3.0` Relay Deep-Links & Full Tester-Grade Trace Inspector):** **Complete & awaiting Root merge into `main`!**
- **`group-U-code` HEAD:** `9ea65b09d26289748059e127c7b72e4165e3c8f4` (`9ea65b0`, stacked cleanly atop `U-P14` `e326e47` and `main@e437698`)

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

### Wave `U-P14` (`U-P14a` Full-Page Operator Trace View + UX Enum Legends + `U-P14b` Phoenix 22.3.0 Relay Deep-Links)
- **Code commit (`group-U-code`):** `e326e47` (atop `main@e437698` / `O-Hotfix-3`; strictly `stackhand/app/operator_api.py`, `frontend/src/operator/`, `frontend/src/__tests__/`, `pytests/app/`)
- **Delivered:**
  - **Full-Page Trace Detail View (`frontend/src/operator/{routing,formatters,enums,EnumBadges,OperatorTraceDetailView,OperatorDashboardApp}.tsx`, `operator.css`):** Replaced narrow `.op-drawer` with dedicated full-width (`max-width: 1600px`) `/operator/traces/<trace_id>` view supporting `pushState`/`popstate`, direct URL / F5 load, **"← Назад к сводке"** + `Escape` shortcut preserving active filters/snapshot, visible grouped Russian Enum Legend cards above BOTH tables, 2-row grouped 12-col desktop-zero-overflow chronology table with vertical group dividers & event-family row accents, color-coded semantic `Исход` pills (`code` + Russian meaning + `title` tooltip), and quick-filter bar (`Все события` / `Ключевые шаги` + Role filter).
  - **Phoenix 22.3.0 Relay Global ID Deep-Links (`stackhand/app/operator_api.py`):** Wired eval-only lazy `resolve_phoenix_project_node_id`, `PhoenixFetchResult.span_node_ids`, and `build_phoenix_trace_url` (ZERO `/projects/default/traces/...` or `?selectedSpanId=` anywhere; `None` when `/v1/projects` fails; `phoenix_url` fallback without `?selectedSpanId=` if span lacks Relay ID; zero network/imports in `client`).
  - **Verified live read-only against Arize Phoenix `22.3.0` (`http://127.0.0.1:6006`, trace `588430c759accea0ce47d630bca6aeb9`):** `phoenix_url=http://127.0.0.1:6006/projects/UHJvamVjdDox/traces/588430c759accea0ce47d630bca6aeb9`, `step.phoenix_span_url=...?selectedSpanNodeId=U3BhbjoxMjg5MA%3D%3D` (`48/48` spans).
- **Verified checks on `e326e47`:**
  - `ruff check stackhand/app pytests/app`: `All checks passed!`; `mypy stackhand/app pytests/app`: `Success: no issues found in 41 source files`.
  - `pytest pytests/app -v`: **`179 passed`** (0 failed); `pytest pytests/observability`: `151 passed, 1 skipped` + 1 pre-O-Hotfix-3 test (`test_cp_o2_acceptance.py:1708`, already coordinated with Senior O).
  - Frontend: `tsc --noEmit` 0 errors, `vitest run` **`8 files / 57 passed (57)`**, `vite build` 0 errors (`1.36s`, `CDN_CHECK=CLEAN`).

### Wave `U-P15` — Full Tester-Grade Operator Trace Inspector (`operator_api.py` + `/operator/traces/<trace_id>`)
- **Code commit (`group-U-code`):** `9ea65b0` (clean commit directly atop `U-P14` `e326e47`; strictly `stackhand/app/{operator_api,__init__}.py`, `frontend/src/operator/`, `pytests/app/`, `frontend/src/__tests__/`)
- **Delivered (per Direct User Override for `/operator/traces/{trace_id}`):**
  - **Backend (`stackhand/app/operator_api.py`, `__init__.py`):**
    - Replaced over-broad `assert_no_secrets` on `/api/operator/traces/{trace_id}` ONLY with targeted `_scrub_private_keys_only` (redacting raw PEM private key blocks & key-material fields `ssh_key`/`conn-ssh-key`/`private_key`/`phoenix_api_key`, while keeping `/api/operator/overview`, `/api/operator/requests`, JSON logs, OTel spans & `/` chat strictly minimized!).
    - Extended `OperatorTraceStepResponse` with rich optional PEM-scrubbed tester fields: `thinking`, `model_output`, `model_input_messages` (normalized across LangChain `type`->`role` & `sent_http_json`), `tool_args`, `tool_result`, `tool_wire_str`, `tool_error`, `first_problem` (from payload AND joined `model_dispatch_validations.first_problem`), `message_kind`/`message_content` (text, questions, structured cards), and `raw_payload`.
    - Added top-level `OperatorTaskDigestResponse` (`task_digest`: `user_prompts`, `final_reply`, `cards_shown`, `questions_asked`, `agents_invoked`, `tools_invoked_count`, `model_calls_count`, `format_retries_count`, `errors_count`, single-source `total_gpu_seconds` & `total_gpu_cost_usd` @ `$0.50/h` with honest `None` when incomplete).
  - **Frontend (`frontend/src/operator/{types.ts,traceHelpers.ts,OperatorTraceDetailView.tsx,operator.css}`):**
    - Top header with 1-click Copy `trace_id` («Скопировано»), KPI strip with Agent flow chips (`inspector → curator` / `orchestrator → local_agent`), working Phoenix `22.3.0` Relay deep-link button, and collapsible **«Суть задачи: Вход → Ответ / Карточка»** card (expanded by default when non-empty).
    - Actionable tester toolbar right above the Chronology table: **«Ключевые шаги (N)»** (**DEFAULT ON**, hiding `state.read`/`state.write`/`status`) | **«Все события (M)»**, quick category chips (`Все`, `Модель (LLM)`, `Ручки и SSH`, `Сообщения`, `Ошибки и отказы (K)`), Role filter, and **«Развернуть все детали» / «Свернуть все»**.
    - Inline `Действие / Аргументы / Кратко` preview right inside every row + smooth expandable full-width row inspector panels (`thinking` + Copy, `model_output`, red `first_problem`, per-message collapsible prompt `messages` with `system` collapsed by default, `tool_args` + `tool_result`/`tool_wire_str` + `tool_error`, structured server card, and `raw_payload`), zero `dangerouslySetInnerHTML`, zero horizontal scrolling on `1280px–1920px`.
- **Verified checks on `9ea65b0`:**
  - `ruff check stackhand/app pytests/app`: `All checks passed!`; `mypy stackhand/app pytests/app`: `Success: no issues found in 41 source files`.
  - `pytest pytests/app -v`: **`180 passed`** (0 failed); full repo `pytest pytests/ -q`: **`1,412 passed, 6 skipped`** + ONLY Group O's `pytests/observability/test_cp_o2_acceptance.py:1707-1723` (already coordinated with Senior O for post-merge update).
  - Frontend: `tsc --noEmit` 0 errors, `vitest run` **`8 files / 59 passed (59)`**, `vite build` `✓ built in 1.37s` (`ZERO CDN URLs`, `ZERO dangerouslySetInnerHTML`).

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
| U-P14 | Full-page `/operator/traces/<id>`, enum legends & Phoenix 22.3.0 Relay deep-links | **Complete (pending Root merge)** | `e326e47` | `2917338` | 179/179 `pytests/app`, 57/57 Vitest, live Phoenix `22.3.0` verified |
| U-P15 | Tester-grade `/operator/traces/<id>` inspector (`thinking`/`args`/`result`/`task_digest`) | **Complete (pending Root merge)** | `9ea65b0` | *(this commit)* | 180/180 `pytests/app`, 59/59 Vitest, `1,412 passed` full pytest, PEM-only scrub |

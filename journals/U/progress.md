# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `deb7419` (includes `U-P1..U-P7`, `A-01..A-07`, `H-P1..H-P8`, `I-1..I-6 Part 2b`, `E-F01..E-F07`)

## Current Status
- **ALL GROUP U PHASES (`U-P1` .. `U-P8`) COMPLETE!**
- **Follow-up Phase `U-P8` (UX Inline Bold Polish & `replay.py` / `test_u_p7_t16` UUID Flake Fix):** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `5b01f77f2cf194588b6ae78dac5b6e744f9bc119` (`5b01f77`, clean fast-forward on `main@deb7419`)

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
- **Code commit (`group-U-code`):** `5b01f77` (synced cleanly on `main@deb7419`)
- **Delivered:**
  - `frontend/src/components/AssistantText.tsx` *(new)* + `ChatSessionView.tsx` + `stackhand.css` — Pure-React worst-case $O(N)$ per-line inline `**bold**` parser (`parseInlineBold`, `renderInlineBold`, `AssistantText`) rendering `<strong>` elements with **zero `dangerouslySetInnerHTML`** across BOTH assistant `.an-copy` branches (`firstTurn.answers` & `turn.answers`, live + archived), while keeping user prompts strictly plain text and preserving single `*` / cron `* * * * *`, unmatched `**` / `****`, and whitespace/newlines. Rebuilt `frontend/dist` (`index-D3lmD3iG.css`, `index-7wU-tTW2.js`).
  - `stackhand/app/replay.py` — Added `_strip_transport_ids_for_search` strictly inside `_render_searchable_text` to exclude synthetic transport IDs (`ollama_local_tool_call_ids`, message `tool_call_id`, direct `id` on `tool_calls`/`invalid_tool_calls`/`ollama_tool_calls` items) from `diagnose_turn_divergence` substring matching (eliminating the ~11% hex-UUID collision root cause from `local-<uuid4().hex>` across both `pytests/app` and live `stackhand-eval localize` stand runs, while keeping `DivergenceReport.model_input`/`model_output` and domain `"id"` args untouched).
  - `pytests/app/test_production_acceptance_u15.py` + `pytests/app/test_replay.py` + `frontend/src/__tests__/assistant_text.test.tsx` — Tightened `test_u_p7_t16` `forbidden_substrings=("45 %",)`, added adversarial UUID collision regression test (`test_u_p8_diagnose_turn_divergence_ignores_transport_uuid_collisions`), and added 9 Vitest suites covering live/archived bold rendering, plain user text, edge cases, linear-time stress, DOM XSS neutrality, and static zero-`dangerouslySetInnerHTML` check.
- **Verified checks (ALL PASS):**
  - Frontend: `tsc --noEmit` 0 errors, `npm run build` (`vite build`) 0 errors (`frontend/dist` freshly built on disk), `vitest run` **6 files / 45 passed (45)**.
  - `ruff check stackhand/app pytests/app`: clean; `mypy stackhand/app pytests/app`: 0 issues across 36 source files.
  - `pytest pytests/app -v`: **119 passed** (0 failed).
  - 50-iteration stress test on `test_u_p7_t16_stand_telemetry_correlation_observations_export_and_offline_replay`: **50/50 passed, 0 failed**.
  - Full repo `pytest` (post-sync with `main@deb7419`): **905 passed, 4 skipped** (exit 0).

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
| U-P8 | UX `**bold**` & `replay.py` flake | **Complete (pending Root merge)** | `5b01f77` | *(this commit)* | 45/45 Vitest, 119/119 `pytests/app`, 50/50 stress, 905 passed full pytest |

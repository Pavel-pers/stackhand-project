# Group U — Plan Notes, Handovers & Deferred Checks Closure

## Peer Senior Roster
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`
- Senior S (Sandbox): `4cc3291c-98ed-45d3-b891-4a22e84e9218`
- Senior O (Observability): `3ce46d6a-45c1-49ca-bbdd-d809845c8d6d`

## Group U Completion Status
All Group U phases (`U-P1` .. `U-P16`, requirements `U01` .. `U15` + UX, flake, audit-cleanliness, eval-only sandbox reset, `O-01`/`O-03`/`O-05`, CP-O1 closeout, Phoenix `22.3.0` Relay deep-links & Tester-Grade `/operator/traces/<id>` Inspector + Chromium visual polish) are implemented, tested, and verified:
- **Production launcher:** `python -m stackhand.app` (`stackhand/app/__main__.py`) + `create_production_app(...)` / `build_production_services(...)` (`stackhand/app/production.py`).
- **Operator Runbook & Pilot Plan:** `stackhand/app/OPERATIONS.md` (updated with §1.4/§2.1 data-governance & archive boundaries).
- **Browser / Frontend Polish:** Built React 19 + TS + Vite 6 SPA (`frontend/dist`) with isolated `/operator` + full-page `/operator/traces/<trace_id>` tester-grade inspector (Apache ECharts `SVGRenderer`, `ZERO_CDN_URLS`, `ZERO dangerouslySetInnerHTML`, 63/63 Vitest passing), safe pure-React inline `**bold**` assistant text rendering (`AssistantText.tsx`), inline SVG `<link rel="icon">` + `/favicon.ico` `200`, OpenAPI & `frontend/src/api/generated.ts` drift-free (`api_typecheck.ts` cleanly under `frontend/src/__tests__/`).

## Promises & Deferred Checks Final Tracking Table
| Check / Item | Deferred From | Status / Closure Evidence | Next Owner (if open) |
|---|---|---|---|
| Real `A02` context assembly & `JournalStoreDispatchSink` | U-P1 | **CLOSED** (`A-02`, `main@e710eb4`) | — |
| Real `I08` `run_turn` telemetry into `JournalStore` | U-P1 | **CLOSED** (`I-3`, `main@e710eb4`) | — |
| Live Phoenix OTLP HTTP ingestion (`127.0.0.1:6006`) + live L40 Ollama `I-5` (12/12) + `I-6` R-7/GPU parity | U-P1 / U-P3 | **CLOSED** (`U-P3` + `I-5` + `I-6` Part 1 + `U-P7` live smoke `trace_id=ad5f6d882b05163735c7d3ad2fd5243a`) | — |
| Built React/Vite production static bundle served on single FastAPI `127.0.0.1` port | U-P3 | **CLOSED** (`U-P4` + `U-P7` real OS `python -m stackhand.app` subprocess) | — |
| Real `H04` `HostReader.preflight` & `recheck_install_rights` (loopback `AsyncSSH`) | U-P2 | **CLOSED (local loopback AsyncSSH)** (`U-P4`, `U-P5`, `U-P7`) | — |
| Real compiled `A-04` `build_work_graph` + `A-06` `build_add_graph` + `H-P5` (all 36 handles) + `H-P6` (`SystemToolkitInstaller`/`SystemServerRemover`, `manifest_version="1"`) wired in `create_production_app` | U-P2 / U-P5 / U-P6 | **CLOSED (full production wiring + loopback AsyncSSH)** in `U-P7` (`1105682`) | — |
| Real OS `SIGKILL` process crash & long-lived TCP SSE `Last-Event-ID` reconnect durability | U-P2 | **CLOSED** in `U-P7` (`test_u_p7_t13_real_subprocess_sse_reconnect_and_sigkill_restart_archive`) | — |
| `DC-U-P4-T10-VM`, `DC-U-P5-T15-VM`, `DC-U-P6-H14-VM`, `DC-U-P4-T13-LIVE`: Live remote DO stand VM (`clean-probe` / stand M) acceptance via `create_production_app` + real `H04`/`H13`/`H14` + live L40 Ollama (`stackhand-qwen38-27b:q8`) + live Phoenix | U-P4 / U-P5 / U-P6 / U-P7 | **HANDED OFF TO ROOT CP3** per Root decision (`H-P7` currently holds exclusive `clean-probe` lock and is landing the Linux `/proc/*` `st_size == 0` `HostSession.read_file` fix; run live `clean-probe` pass via `create_production_app` immediately after `H-P7` merges!) | Root Agent (CP3 live acceptance) + Group H (`H-P7`) |
| Full multi-group stand baseline e2e `F05-T08..T11` / `E-F06` | U-P3 | **HANDED OFF TO CP3/CP4** (`E-F05`/`E-F06` + `I-6` Part 2 using merged `U12`/`U13`/`U14` + `create_production_app`) | Group E + Group I + Root |
| Live Chromium `**bold**` rendering in `.an-copy` & `test_u_p7_t16` / `replay.py` random UUID collision flake | CP3 / Senior I | **CLOSED** in `U-P8` (`5b01f77`: `AssistantText.tsx`, `replay.py` `_strip_transport_ids_for_search`, 45/45 Vitest, 50/50 stress check, 905 passed full pytest) | — |
| Independent Group U audit refactoring wave (unified `scrub_secret_text`, `materialize_known_hosts`, `api_typecheck.ts` relocation, `requestJson<T, E>`, `_open_reader_from_hooks`, dead-code cleanup) | Independent Audit / Root | **CLOSED** in `U-P9` (`4639f06`: `-425` net production LOC, 48/48 Vitest, 123/123 `pytests/app`, 927 passed full pytest, `ruff 0.17.6` + `mypy` clean) | — |
| Eval-only `GET /internal/sandbox/status` & `POST /internal/sandbox/reset` (`U-P10`, prerequisite for Group S `S-P2`) | Group S (`docs/plans/S/README.md` §3) | **CLOSED** (`U-P10`, merged `f37ac88` / `827fe3c`) | — |
| `O-01` Request Correlation, Dual Clocks, Safe Logs, OTel Firewall, Trace Lookup & `O-03` Group U Hooks (`U-P11`) | `RD-008` / `OD-002` | **CLOSED** (`U-P11`, merged `6a185f3` + CP-O1 Finding 2 closed in `U-P12` `5fc85a3`) | Live Phoenix stand check (`O-01-T04`, `O-05-T10`) runs on stand once tunnel `127.0.0.1:6006` & GPU return |
| `O-05` Request/Session SLI Engine, Read-Only `/api/operator/*`, Local ECharts SVG `/operator` Dashboard & CP-O1 Span Links (`U-P12`) | `RD-008` item 4 / `O-05` | **CLOSED** (`U-P12`, merged `94c0d4d`) | — |
| CP-O1 Findings 4 & 5 (`install_operation_id != preflight_operation_id`, `ReplayToolRecord.wire_str`) + `/operator` P95 label polish (`U-P13`) | CP-O1 (`O-01-T02`, `O-03-T12`) & Root Chromium check | **CLOSED** (`U-P13`, merged `effe3bf`) | — |
| Full-page `/operator/traces/<trace_id>`, visible Russian enum legends & Phoenix `22.3.0` Relay deep-links (`U-P14`) + Tester-Grade Trace Inspector (`U-P15`) | Live UX review, Phoenix `22.3.0` & Direct User Override | **CLOSED** (`U-P14`+`U-P15` merged `ad38301`; `O-Hotfix-4` synced `test_cp_o2_acceptance.py` on `main@3a6c8c9`) | — |
| Live Chromium visual & tester-UX polish (`4×2` KPI strip, `.op-enum-code` nowrap, non-breaking `н/д` + wider search, multi-card `<details>` + Enum Legend toggle, amber `ok · формат ✗` pill) (`U-P16`) | Root live Chromium `1440×900` / `1280×800` screenshots | **CLOSED** in `U-P16` (`8be3352`: 63/63 Vitest, `tsc --noEmit` 0 errors, `vite build` 1.34s, 0 CDN, 0 XSS) | — |

# Group U — Progress Journal

**Owner:** Senior Agent U (`848e266a-f518-46d9-a396-1b56b8155b2b`)
**Scope:** Interface, Storage, Session API & Observability (`stackhand/app/`, `frontend/`, `pytests/app/`)
**Latest `main` synced:** `0a71740` (all CP2 dependencies merged: `A-01..A-06`, `H-P1..H-P6`, `I-1..I-6 Part 1`, `U-P1..U-P6`, `E-F01..E-F05`)

## Current Status
- **ALL 7 GROUP U PHASES (`U-P1` .. `U-P7`, covering `U01` .. `U15`) COMPLETE!**
- **Final Phase `U-P7` (`U15`):** **Complete (awaiting Root merge into `main`)**
- **`group-U-code` HEAD:** `1105682f69fca7845458934a6069f269cf23998f` (`1105682`, direct fast-forward on `main@0a71740`)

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
- **Code commit (`group-U-code`):** `1105682` (direct fast-forward on `main@0a71740`)
- **Delivered:**
  - `stackhand/app/production.py` — Zero-mock `ProductionServicesBundle`, `build_production_services(...)`, `create_production_app(...)` wiring real `ServerRepository`, `JournalStore` (with stand-only `TelemetryRecorder` span correlation), `H04PreflightChecker`, `H04RightsRechecker`, `H-P5` `HandleExecutor` (all 36 handles), `H-P6` `SystemToolkitInstaller` + `SystemServerRemover` + `ToolkitInstanceMetadata.to_host_runtime_context(...)` + CP2 `manifest_version="1"` / `manifest_to_install_spec(build_toolkit_manifest(...))` bridge, `InstallCommitCoordinator` (`120 s`/`60 s` RD-005), `ServerDeletionService` (`60 s` RD-005), `A-04` `build_work_graph`, `A-06` `build_add_graph`, Group I `OllamaAttempt` (`stackhand-qwen38-27b:q8` default) + `ContextBudgetGate` + `TurnRunner` + `JournalStoreTurnObserver`, `LangGraphSessionRunner(recursion_limit=1000)`, and built React SPA (`frontend/dist`).
  - `stackhand/app/__main__.py` — Single-process CLI launcher (`python -m stackhand.app`, `--check-config`, `STACKHAND_*` env vars, strict client-mode rejection of `--phoenix-endpoint`).
  - `stackhand/app/OPERATIONS.md` — Concise Russian operator runbook & pilot guide (deployment, SSH port-forward, JSON logs & SLI SQL, incident triage by server/time/message, eval-gated model/prompt updates & rollback, toolkit refresh via delete+readd, and §1.1 pilot plan with `<= 60 %` direct-checks, `<= 50 %` trivial outages, zero-baseline absolute-counts rule, new-engineer autonomy, and silent-problem tracking).
  - `stackhand/app/{telemetry.py,journal.py,api.py,preflight.py,install.py,__init__.py}` & `frontend/index.html` — Non-contextvar `ActiveTelemetrySpan` OTel span correlation in `JournalStore.append` (stand-only), PEP 562 lazy exports eliminating `stackhand.agents` circular import, optional `connection_resolver` pass-through for H04/H13/H14/H-P5 loopback routing, inline SVG `<link rel="icon">` matching `StackhandLogo` + `GET /favicon.ico` (`include_in_schema=False`, `200`, OpenAPI byte-identical).
  - `pytests/app/test_production_acceptance_u15.py` (17 tests) + `frontend/src/__tests__/acceptance_u15.test.tsx` (8 test suites).
- **Verified checks (`U-P7-T01` .. `U-P7-T18` ALL PASS):**
  - `pytests/app`: **118 passed** (incl. real OS `python -m stackhand.app` subprocess launch, live TCP SSE disconnect/`Last-Event-ID` reconnect, real `SIGKILL` + fresh subprocess restart archive durability, full `A-06` + `H-P6` `manifest_version="1"` + `H-P5` `host.backup_files` `/mnt/nas/pg` round-trip, `U13` recalculation, `U14` observations export + offline replay, and `OPERATIONS.md` triage SQL execution).
  - Full repo `pytest -q`: **782 passed** (100% green, 0 failed, 0 skipped).
  - Frontend: `tsc --noEmit` 0 errors, `npm run build` (`tsc -b && vite build`) 0 errors, `vitest run` **36/36 passed** (5 test files).
  - `ruff check stackhand/app pytests/app`: clean; `mypy stackhand/app pytests/app`: 0 issues across 36 source files.
  - `python -m stackhand.app --check-config`: PASS (exit 0).
  - Live L40 Phoenix OTLP smoke (`python -m stackhand.app.telemetry --phoenix-smoke`): `healthz=200`, `otlp_http=[200, 200]`, `phoenix_trace_verified=true` (`trace_id="ad5f6d882b05163735c7d3ad2fd5243a"`).
- **Deferred live-VM handoff to Root CP3:** Per Root decision, live remote DO VPS execution on `clean-probe` (`DC-U-P4-T10-VM`, `DC-U-P5-T15-VM`, `DC-U-P6-H14-VM`) waits for `H-P7`'s Linux `/proc/*` `st_size == 0` fix and executes cleanly in Root's CP3 live acceptance pass via `create_production_app(...)`!

## Complete Phase Roadmap
| Phase | Tasks | Status | Code Commit | Docs Commit | Notes |
|---|---|---|---|---|---|
| U-P1 | U01, U02, U05 | **Merged** | `867e927` | `5eb067b` | All T01–T12 PASS |
| U-P2 | U03, U04 | **Merged** | `64e5569` | `ec07aae` | All T01–T16 PASS |
| U-P3 | U12, U13, U14 | **Merged** | `0c3d11d` | `0f32388` | T01–T11 + live Phoenix smoke PASS |
| U-P4 | U06, U07 | **Merged** | `fdb92d2` | `ee50509` | All T01–T13 PASS |
| U-P5 | U08, U09 | **Merged** | `0d8da7a` | `fa18ab4` | T01–T14 + T15 sim PASS |
| U-P6 | U10, U11 | **Merged** | `e8e31d0` | `372a590` | All T01–T18 PASS |
| U-P7 | U15 | **Complete (pending Root merge)** | `1105682` | *(this commit)* | All T01–T18 PASS; 782/782 pytest, 36/36 Vitest, `vite build`+ruff+mypy clean |

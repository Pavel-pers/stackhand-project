# Group U — Plan Notes, Dependencies & Deferred Checks

## Peer Senior Roster (for direct coordination)
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Immediate Handovers Once `U-P3` Merges to `main`
- **Notify Senior I (`I-5`, `I-6`):** Share `build_stand_config` (`ollama_base_url`, `phoenix_otlp_endpoint="http://127.0.0.1:6006/v1/traces"`, `gpu_hourly_rate_usd=0.50`), `TelemetryRecorder` (`trace_model_call` verified live against L40 Phoenix), and `compute_sli_report` / `compute_latency_stats` / `compute_resource_stats` (`stackhand.app.metrics`).
- **Notify Senior E (`E-F04`, `E-F05`):** Share `export_observations_bundle`, `save_observations_bundle`, `load_observations_bundle`, `ReplayedHandleExecutor`, `diagnose_turn_divergence`, `ManifestIdentity` / `compare_manifest_identities` (`stackhand.app.replay`), plus `stackhand.app.metrics` and `TelemetryRecorder` (live Phoenix smoke verified `trace_id=a2913f9724b842af7307753f4c23dc86`).

## Upcoming Phases & Notes
1. **Phase U-P4 (`U06`, `U07` — React/TS/Vite Workspace Chat, Server List/Detail & Add Form):**
   - Read `docs/plans/U/U-P4.md`, `docs/mockups/README.md` (and all 8 HTML mockups!), `docs/canon/design/screens.md`, `frontend-shell.md`, `frontend-chat.md`, `frontend-servers.md`, `frontend-state.md`, `frontend-scenarios.md`.
   - Build the real React 19 + TypeScript + Vite 6 client in `frontend/` using generated `frontend/src/api/generated.ts` & `types.ts`, test with Vitest + `@testing-library/react` + `jsdom` (already pre-installed in `frontend/node_modules`!) AND verify `vite build` output served from FastAPI `StaticFiles` (`U-P3` static check closure!).
   - Wire real **`H04`** preflight (`stackhand.handles`: `Connection(host=creds.ip, user=creds.user, private_key=creds.get_ssh_key(), known_hosts=...)`, `HostReader(conn).preflight(policies, applicable_tags=None, timeout_s=30.0)`) into `PreflightChecker` (`POST /servers/preflight`)!
   - Wire real Group A (`A-03..A-04`) + Group I (`I-4`) once merged (or inspect what's merged on `main` when `U-P4` starts).
2. **Phase U-P5 (`U08`, `U09` — Card Consent, Single-Run Install & Commit Reconciliation):**
   - Wire real `HostReader(conn).recheck_install_rights(...)`, real `H13` installer (`H-P6`), and `U09` commit/reconciliation once `H05` timeout & `H-P6` land.
3. **Phase U-P6 (`U10`, `U11` — Deletion, Re-add & §2.2 Public Outcomes):**
   - Wire real `H14` `ServerRemover` (`H-P6`) + transitions `A09`/`A11` + verify all §2.2 outcomes.
4. **Phase U-P7 (`U15` — Full E2E Acceptance & Operator Guide):**
   - Close all deferred stand checks (real A/H/I/E integration, long-lived SSE reconnect & real OS process-kill durability, full live stand `U-P3-T12`, both engineer paths, operator runbook).

## Promises & Deferred Checks Tracking
| Check / Item | Deferred From | Status / Trigger to Revisit & Close | Target Phase | Owner |
|---|---|---|---|---|
| Real `A02` context assembly & `JournalStoreDispatchSink` against `ServerRepository` / `JournalStore` | U-P1 | **CLOSED** on `main@e710eb4` (`A-02` `fdc647a`) | — | Group U + A |
| Real `I08` `run_turn` telemetry (`JournalStoreTurnObserver`) into `JournalStore` + `ev` + `SLI_SQL_QUERY` | U-P1 | **CLOSED** on `main@e710eb4` (`I-3` `0c9dc73`) | — | Group U + I |
| Live Phoenix OTLP HTTP ingestion smoke (`http://127.0.0.1:6006/v1/traces`) | U-P1 | **CLOSED** in `U-P3` (`trace_id=a2913f9724b842af7307753f4c23dc86`, `phoenix_trace_verified=True`) | — | Group U |
| Built React/Vite production static bundle served on single FastAPI `127.0.0.1` port | U-P3 (synthetic static dir) | Vite build in `U-P4` | U-P4 (`U06`) | Group U |
| Real `H04` `HostReader.preflight` wired into `PreflightChecker` (`POST /servers/preflight`) | U-P2 (`H-P2` merged `main@f10af22`) | Start of `U-P4` | U-P4 (`U07`) / U-P7 | Group U + H |
| Real `A-03..A-06` LangGraph runtime wired into `LangGraphSessionRunner` | U-P2 (scripted LangGraph) | After `A-03..A-06` merge | U-P4 / U-P5 / U-P7 | Group U + A |
| Real `H13` `ToolkitInstaller` + `recheck_install_rights` + `U09` commit/reconciliation | U-P1 / U-P2 | After `H05` timeout & `H-P6` merge | U-P5 (`U09`) / U-P7 | Group U + H |
| Real `H14` `ServerRemover` (`DELETE /servers/{id}`) | U-P1 / U-P2 | After `H-P6` merge | U-P6 (`U10`) / U-P7 | Group U + H |
| Full multi-group stand e2e `U-P3-T12` / `F05-T08..T11` (`A-04` + `H` + `I-5` + `E-F04` + live Phoenix) | U-P3 (local offline + live Phoenix smoke passed) | Stand integration with `A-04`, `H`, `I-5`, `E-F04` | E-F05 / U-P7 | Group U + E + I + A + H |
| Stand-scale long-lived SSE disconnect & real OS process-kill durability | U-P2 (local live uvicorn TCP + simulated SQLite restart) | Full stand assembly | U-P7 (`U15`) | Group U |

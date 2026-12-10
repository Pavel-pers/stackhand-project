# Group U — Plan Notes, Dependencies & Deferred Checks

## Peer Senior Roster (for direct coordination)
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Immediate Handovers Once `U-P2` Merges to `main`
- **Notify Senior A (`A-03..A-06`):** Share `SessionGraphRunner`, `LangGraphSessionRunner`, `SessionRuntimeContext`, `GraphInterruptResult`, `GraphCompletedResult`, `SessionManager`, and `stackhand.app.openapi_export.build_protocol_examples()` (confirming U03 already single-sources `allowed_inputs_for_wait`, `CloseReason`, `WaitKind`, `GraphMode` from `stackhand.agents`).
- **Notify Senior H (`H-P3..H-P6`):** Share U-P2 injectable protocols `PreflightChecker`, `ToolkitInstaller`, `ServerRemover` (`stackhand.app.graph_adapter`) so H13/H14 receipts align seamlessly for `U-P4`/`U-P5`/`U-P6`.

## Upcoming Phases & Notes
1. **Phase U-P3 (`U12`, `U13`, `U14` — Two Envs, OTel→Phoenix, SLI SQL & Replay Export):**
   - Depends on merged `U-P1` + `U-P2`. Deliver U12 client/stand configuration to `I-5`, U14 observations export (`runs/<id>/observations` matching `eval-results.md`) to `E-F04`/`E-F05`, and U13 SLI/latency/GPU-cost queries (`operations.md`) to `I-6`/`E-F05`.
   - Remember **RD-003**: Stand GPU hourly rate is `$0.50/hour` for `I11`/`E16`, while `U-P3-T09` tests `$0.35/hour` (72s = 0.02 GPU-h = $0.007) -> parameterize `gpu_hourly_rate_usd` with default `0.50`!
   - Test both local client mode (single uvicorn on `127.0.0.1` serving static + REST + SSE, JSON file app logs, ZERO OTel exporter / external telemetry) and stand mode (OpenTelemetry spans for model & tool calls exported to in-memory/test OTLP/Phoenix receiver, `trace_id`/`span_id` correlated in `JournalStore`, zero SSH key in attributes/logs/exports).
   - Defer live stand Phoenix/Ollama/E-F04 check `U-P3-T12` cleanly with trigger to `E-F04`/`E-F05` & `U-P7` if stand Phoenix is not yet live during `U-P3`.
2. **Phase U-P4 (`U06`, `U07` — React Workspace Chat, Server List/Detail & Add Form):**
   - Build React/TS/Vite frontend using the 8 HTML mockups (`docs/mockups/`) + generated `frontend/src/api/generated.ts` & `types.ts`!
   - Wire real **`H04`** preflight ALREADY merged on `main@f10af22` (`stackhand.handles`: `Connection(host=creds.ip, user=creds.user, private_key=creds.get_ssh_key(), known_hosts=...)`, `HostReader(conn).preflight(policies, applicable_tags=None, timeout_s=30.0)`, `TransportFailure`) into `PreflightChecker`!
   - Wire real Group A (`A-03..A-04`) + Group I (`I-4`) once merged.
3. **Phase U-P5 (`U08`, `U09` — Card Consent, Single-Run Install & Commit Reconciliation):**
   - Wire real `HostReader(conn).recheck_install_rights(...)` (`H-P2`), real `H13` installer (`H-P6`), and `U09` commit/reconciliation (`ServerRepository.create_install_intent` / `commit_server_from_intent` / `reconcile_commit`) once `H05` timeout & `H-P6` land.
4. **Phase U-P6 (`U10`, `U11` — Deletion, Re-add & §2.2 Public Outcomes):**
   - Wire real `H14` `ServerRemover` (`H-P6`) + transitions `A09`/`A11` + verify all §2.2 outcomes.
5. **Phase U-P7 (`U15` — Full E2E Acceptance & Operator Guide):**
   - Close all deferred stand checks (real A/H/I/E integration, long-lived SSE reconnect & real process kill/restart, live Phoenix trace correlation, both engineer paths).

## Promises & Deferred Checks Tracking
| Check / Item | Deferred From | Trigger to Revisit / Close | Target Phase | Owner |
|---|---|---|---|---|
| Real `A02` context assembly & `A-03..A-06` LangGraph runtime wired into `LangGraphSessionRunner` | U-P1 / U-P2 (scripted LangGraph) | After A-03..A-06 merge | U-P4 / U-P5 / U-P7 | Group U + A |
| Real `H04` `HostReader.preflight` wired into `PreflightChecker` (`POST /servers/preflight`) | U-P2 (stub `PreflightChecker`; `H-P2` already merged on `main@f10af22`) | Start of U-P4 | U-P4 (`U07`) / U-P7 | Group U + H |
| Real `H13` `ToolkitInstaller` + `recheck_install_rights` + `U09` commit/reconciliation | U-P1 / U-P2 (stub `ToolkitInstaller`) | After H05 timeout & H-P6 merge | U-P5 (`U09`) / U-P7 | Group U + H |
| Real `H14` `ServerRemover` (`DELETE /servers/{id}`) | U-P1 / U-P2 (stub `ServerRemover`) | After H-P6 merge | U-P6 (`U10`) / U-P7 | Group U + H |
| Real `I08` `run_turn` telemetry into `JournalStore` | U-P1 (synthetic fixtures) | After I-3 merge | U-P3 / U-P7 | Group U + I |
| Real OpenTelemetry `trace_id`/`span_id` into stand Phoenix (`U-P3-T12`) | U-P1 (injected span IDs) | After U-P3 + E-F04 stand Phoenix | U-P3 / U-P7 | Group U + E |
| Real `E-F03`/`E-F05` replay runner over U02 journal | U-P1 (unit replay fixture) | After E-F03/E-F05 merge | U-P3 / U-P7 | Group U + E |
| Stand-scale long-lived SSE disconnect & real OS process-kill durability | U-P2 (local live uvicorn TCP + simulated SQLite restart) | Full stand assembly | U-P7 (`U15`) | Group U |

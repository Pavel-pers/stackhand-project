# Group U — Plan Notes, Dependencies & Deferred Checks

## Peer Senior Roster (for direct coordination)
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Immediate Handovers Once `U-P1` Merges to `main`
- **Notify Senior A (`A-01`/`A-02`):** Share exact exported `stackhand.app.servers` role projections (`list_orchestrator_projections`, `resolve_server_for_delegate`, `get_local_agent_projection`, `build_inspector_projection`, `build_curator_projection`, `CardDraft.to_graph_dict`) and `stackhand.app.journal.JournalStore` event receiver + `python -m stackhand.app.examples`.
- **Notify Senior H (`H-P2`):** Share exact `TransportCredentials` / `get_transport_credentials` / `get_intent_transport_credentials` / `form_to_transport_credentials` and confirm 100% live wire compatibility verified against merged `stackhand/handles/results.py` (`Observation.wire()` / `HandleError.wire()`).
- **Notify Senior I (`I-3`):** Share `JournalStore` model attempt emitters (`record_model_preflight`, `record_model_started`, `record_model_finished`, `record_dispatch_validation`) with `model_call_id`, `attempt_no`, `elapsed_ns`, nullable engine tokens.
- **Notify Senior E (`E-F02`/`E-F03`):** Share `JournalStore`, `extract_replay_tool_record`, `ReplayToolRecord`, and `SLI_SQL_QUERY` / `ev` view.

## Upcoming Phases & Notes
1. **Phase U-P2 (U03, U04 — Public REST/SSE API & Background Sessions):**
   - Depends on merged `U-P1` + `A-01` role wait/transition contract (can proceed with scripted LangGraph + isolated H outcomes before A-03–A-06 / H-P6).
   - Wire `ServerRepository` (`ServerNotFoundError` -> 404 `{"code": "server_not_found"}`, `ServerReadError` -> 500 `{"code": "server_read_failed"}`, `Cache-Control: no-store`), `JournalStore.list_chat_registry`, `get_session_archive`, `list_public_events`, `record_feedback`, single-active-session lock, `command_id` idempotency, `wait_id` atomic consumption, `confirm` protected phase (`can_stop=false`), `GET /sessions/{sid}/events` SSE with `after` & `Last-Event-ID` priority, and OpenAPI → TypeScript type generation + URL-encoded opaque `server_id` (`A+б?#`).
   - Check if Node/npm/`openapi-typescript` (or TS toolchain) is installed in `coder-U` before starting U-P2 TypeScript type generation — escalate to Root if needed!
2. **Phase U-P3 (U12, U13, U14 — Two Envs, OTel→Phoenix, SLI SQL, Replay Export):**
   - Depends on `U-P1` + `U-P2`. Deliver U12 config to `I-5`, U14 observations export to `E-F04`/`E-F05`.
   - Note RD-003: Stand GPU hourly rate is `$0.50/hour` (parameterize GPU rate in U13 calculations so U-P3-T09 unit check with `$0.35/hour` AND stand default `$0.50/hour` both work cleanly).
3. **Phase U-P4..U-P7:**
   - U-P4: React/TS/Vite frontend from 8 HTML mockups (`docs/mockups/`) + `H04` preflight + `A-03..A-04`/`I-4`.
   - U-P5: Card consent, `H13` install + `U09` commit/reconciliation (needs H05 timeout decision & `clean-probe` VM).
   - U-P6: `U10` deletion (`H14`), re-add, `U11` §2.2 outcomes.
   - U-P7: Full end-to-end acceptance (`U15`) & closing all deferred checks.

## Promises & Deferred Checks Tracking
| Check / Item | Deferred From | Trigger to Revisit / Close | Target Phase | Owner |
|---|---|---|---|---|
| Wire `ServerRepository` & `JournalStore` into FastAPI HTTP/SSE (`Cache-Control: no-store`, 404/500 JSON schemas) | U-P1 | Start of U-P2 | U-P2 (T01–T16) | Group U |
| Real A02 context assembly over U01 projections | U-P1 (synthetic fixtures) | After A-01/A-02 merge | U-P4 / U-P7 | Group U + A |
| Real H04/H13/H14 SSH transport & installer receipts over `get_transport_credentials` & `commit_server_from_intent`/`reconcile_commit` | U-P1 (synthetic fixtures; H-P1 wire shape already verified) | After H-P2 / H-P6 merge | U-P4 / U-P5 / U-P6 / U-P7 | Group U + H |
| Real I08 `run_turn` telemetry into `JournalStore` | U-P1 (synthetic fixtures) | After I-3 merge | U-P3 / U-P7 | Group U + I |
| Real OpenTelemetry `trace_id`/`span_id` propagation into Phoenix | U-P1 (injected span IDs) | After U-P3 + E-F04 stand Phoenix | U-P3 (T12) / U-P7 | Group U + E |
| Real E-F03/E-F05 replay runner over U02 journal | U-P1 (unit replay fixture) | After E-F03/E-F05 merge | U-P3 / U-P7 | Group U + E |

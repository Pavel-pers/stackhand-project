# Group U — Plan Notes, Dependencies & Deferred Checks

## Peer Senior Roster (for direct coordination)
- Root: `fc8f1fcd-aebc-44e0-89e4-b377bc6c8a16`
- Senior A (Agents): `7b866296-d9ff-4079-a7cc-b0baba58fa9c`
- Senior H (Handles): `b6daab61-b7b4-481f-97a2-e34dc9023f53`
- Senior I (Inference): `6f5202fa-d593-43ad-b178-c29e9bc2c642`
- Senior E (Evaluation): `2a8a7af9-cb50-49e1-8d56-0dad1e73db67`

## Upcoming Phases & Downstream Handovers
1. **After U-P1 merges to `main`:**
   - Notify Senior A (`A-01`/`A-02`): U01 role projections (`orchestrator`, `local_agent`, `inspector`, `curator`, `card`) and U02 `JournalStore` event receiver + executable examples are live in `stackhand/app/`.
   - Notify Senior H (`H-P2`): SSH transport-only credential retrieval (`get_transport_credentials` / `get_intent_transport_credentials`) and install-intent / commit-reconcile contract are live.
   - Notify Senior I (`I-3`): U02 `JournalStore` (`model.preflight`, `model.started`, `model.finished` with `model_call_id`, `attempt_no`, `elapsed_ns`, nullable engine usage) is live.
   - Notify Senior E (`E-F02`/`E-F03`): U02 event envelope, `tool.finished` (`Observation.wire()` / `HandleError`, `is_fixture`, `fixture_ref`), and `extract_replay_tool_record` are live.
2. **Phase U-P2 (U03, U04):**
   - Depends on U-P1 + A01 contract (`docs/plans/A/A-01.md`). Can build against scripted LangGraph + fake H outcomes before A-03–A-06/H-P6 merge.
   - Must generate TypeScript client types from FastAPI OpenAPI and validate URL-encoded opaque `server_id` (e.g. `A+б?#`).
3. **Phase U-P3 (U12, U13, U14):**
   - Depends on U-P1 + U-P2. Delivers client/stand configs (handover to I-5), OTel→Phoenix instrumentation, SQL SLI queries (`operations.md`), latency/GPU-cost stats, and replay export (`runs/<id>/observations` for E-F04/E-F05).
   - Note RD-003: GPU hourly rate on stand is `$0.50/hour` for I11/E16 cost calculations (while U-P3-T09 unit check tests parameterized rate e.g. `$0.35/hour` — make GPU rate a parameter, defaulting to `$0.50/hour` per RD-003!).
4. **Phase U-P4..U-P7:**
   - U-P4: React/TS/Vite frontend from 8 HTML mockups (`docs/mockups/`) + `H04` preflight + `A-03..A-04`/`I-4`.
   - U-P5: Card consent, `H13` install + `U09` commit/reconciliation (needs H05 timeout resolution & `clean-probe` VM).
   - U-P6: `U10` deletion (`H14`), re-add, `U11` §2.2 outcomes.
   - U-P7: Full end-to-end acceptance (`U15`) & closing all deferred checks.

## Promises & Deferred Checks Tracking
| Check / Item | Deferred From | Trigger to Revisit / Close | Target Phase | Owner |
|---|---|---|---|---|
| Real A02 context assembly with U01 projections | U-P1 (local fixtures) | After A-01/A-02 merge | U-P4 / U-P7 | Group U + A |
| Real H04 SSH transport reading `get_transport_credentials` | U-P1 (local test sink) | After H-P2 merge | U-P4 / U-P7 | Group U + H |
| Real I08 `run_turn` telemetry into `JournalStore` | U-P1 (local fixtures) | After I-3 merge | U-P3 / U-P7 | Group U + I |
| Real OTel span `trace_id`/`span_id` in Phoenix | U-P1 (injected span IDs) | After U-P3 + E-F04 stand Phoenix | U-P3 (T12) / U-P7 | Group U + E |
| Real E-F03 replay runner over U02 journal | U-P1 (unit replay fixture) | After E-F03/E-F05 merge | U-P3 / U-P7 | Group U + E |

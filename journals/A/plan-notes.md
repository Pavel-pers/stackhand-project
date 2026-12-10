# Group A — Plan Notes, Dependencies & Deferred Checks

## Upcoming Phases & Cross-Group Dependencies
- **A-01 (merged @ `4fdf7d4` / `main@4f3fd0e`):** Role capability tables, graph state, A02 context assembly.
- **A-02 (completed @ `0682512` on `main@dc498df`, awaiting merge):** Common 4-role dispatcher (`A03`), verbatim diagnostic formatter (`A04`), unified executor/quotas/streaks + `JournalStore` sink (`A05`). Closed `DC-A01-02b`.
- **A-03 (next — starts upon Root merge of `A-02`):** Implement `A06`, `A09`, `A13`:
  - `StateGraph` for work session with `InMemorySaver` wired to `U-P2`'s `stackhand.app.graph_adapter` (`SessionGraphRunner` / `LangGraphSessionRunner`, `SessionRuntimeContext`) & `SessionManager`!
  - Atomic physical-send POST admission counter (100 work / 400 add) & cooperative Stop cancellation — **IMPORTANT:** share exact `A06` physical-send admission / Stop cancellation interface signature with Senior I (`6f5202fa-d593-43ad-b178-c29e9bc2c642`) immediately when launching `A-03` so `I-3` (`run_turn`) wires cleanly into it!
  - Work dialog via `interrupt()` / `Command(resume=...)` (`prompt`, `question`, 7 `ask-user` -> `question_limit`, 3 delivered `answer-user`/`reject` -> `answer_limit`).
  - Versioned Russian orchestrator prompt file (`A13`) aligned with `docs/canon/prompts/orchestrator.md` + `H06` descriptions, with SHA-256 prompt version hash recorded in journal.
  - Stubbed `delegate` result in `A-03` (preserving `A-02` IP-disambiguation validation); real SSH preflight (`H-P2`) & local agent subgraph connect in `A-04`.
- **A-04:** Needs `A-01..A-03`, `H-P2` (`HostReader.before_delegate`, `HandleExecutor`, already merged @ `f10af22`!), `H-P5` (type A handles), `U` events.
- **A-05 / A-06:** Needs `H-P2` (`insp.*`, `recheck_install_rights`), `H-P6` (`H13` installer), `U-P4`/`U-P5` (form admission & atomic commit `U09`).
- **A-07:** Full end-to-end acceptance of work + add graphs with real I, H, U, and E contracts.

## Promises & Deferred Checks (with Revisit Triggers)

| ID | Description | Status | Reason Deferred | Revisit Trigger |
|---|---|---|---|---|
| `DC-A01-01` | Live Ollama render check (A-01 check row 10: `/api/show` `thinking.values` confirms `low`, `ModelInput` ↔ HTTP JSON ↔ actual Ollama render preserving thinking after `[Граф]` marker and user `reply`) | Open (Deferred) | Requires live L40 Ollama stand & Group I `I-5` | Execute when Group I completes `I-5` on L40 stand |
| `DC-A01-02a` | Integration of A02 context assembly with real `stackhand.inference` (`I-1`) and `stackhand.handles` (`H-P1`) | **Closed in `A-01` (`5fdf256`)** | — | Verified by `test_inference_integration_a02.py` and `test_handles_integration_a02.py` |
| `DC-A01-02b` | Integration re-verification of A02 allowlist projections with real SQLAlchemy `stackhand.app` U01 `ServerRepository` & `deferred_raiseload=True` | **Closed in `A-02` (`0682512`)** | — | Verified by `test_u01_u02_integration_a02.py` |
| `DC-A02-01` | Integration of A-02 dispatcher into LangGraph `StateGraph` with `run_turn`, 100/400 POST budget, `interrupt()`/Stop | Open (Planned) | By phase plan (`A-03` scope) | Close in Phase `A-03` |
| `DC-A02-02` | Integration of A-02 dispatcher/executor with real SSH preflight (`H-P2` `before_delegate`) and real handle execution (`HandleExecutor`) | Open (Planned) | By phase plan (`A-04` & `A-05` scope) | Close in Phases `A-04` and `A-05` |

## Confirmed Merged Cross-Group Contracts (`main@dc498df`)
- **Group I (`I-1` @ `2493df8`, `I-2` merged):** `stackhand.inference` (`ModelInput`, `ModelConfig`, `PreparedRequest`, `Reply`, `Failure`, `NotSent`, `TurnOutcome`, `EngineMetrics`, `prepare_request`, `decode_ollama_reply`, `RAW_TOOL_CALLS_KEY`, `REASONING_CONTENT_KEY`, `LOCAL_TOOL_CALL_IDS_KEY`, `local_tool_call_ids`, plus `I-2` tokenizer/renderer/57,344 budget gate).
- **Group H (`H-P1` @ `eb2e0c4`, `H-P2` @ `f10af22`):**
  - `H-P1`: `CATALOG`, `HANDLES_BY_NAME`, `available`, `get_handle`, `normalize_tags`, `parse_iso_datetime`, `Observation`, `HandleError`, `HandleResult`, `validate_handle_arguments`, `ValidationContext`, `INSPECTOR_CHECKLIST`, `expected_checks`, `checklist_for_inspection`.
  - `H-P2`: `Connection`, `HostReader` (`await before_delegate`, `await recheck_install_rights`), `HandleExecutor().execute(...)`, `HostRuntimeContext`.
- **Group U (`U-P1` @ `4f3fd0e`, `U-P2` @ `0fec233`):**
  - `stackhand.app.servers.ServerRepository`, `ServerRow`, `CardDraft`, `build_confirmation_card`.
  - `stackhand.app.journal.JournalStore` (`record_dispatch_validation`, `record_tool_started`, `record_tool_rejected`, `record_tool_finished`, `record_system_error`, `redact_secrets`, `extract_replay_tool_record`).
  - `stackhand.app.graph_adapter` (`SessionGraphRunner`, `LangGraphSessionRunner`, `SessionRuntimeContext`, `GraphInterruptResult`, `GraphCompletedResult`), `stackhand.app.sessions.SessionManager`.
- **Group E (`E-F01` merged):** Eval fixtures/scenarios foundation ready on `main@dc498df`.

## Pending Notifications After `A-02` Merge
- Notify Senior I (`6f5202fa-d593-43ad-b178-c29e9bc2c642`): `A-02` merged + align `A06` physical-send admission & Stop cancellation signature for `I-3` (`run_turn`) / `A-03`.
- Notify Senior U (`848e266a-f518-46d9-a396-1b56b8155b2b`) & Senior E (`2a8a7af9-cb50-49e1-8d56-0dad1e73db67`): `A-02` dispatcher (`fmt_json`, `fmt_schema`, `format_valid`, `executed`, `JournalStoreDispatchSink`) merged & live-tested against `JournalStore` and `ServerRepository`.

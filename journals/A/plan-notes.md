# Group A — Plan Notes, Dependencies & Deferred Checks

## Upcoming Phases & Cross-Group Dependencies
- **A-01 (completed @ `5fdf256`, awaiting merge):** Verified with real `I-1` (`stackhand.inference`) and real `H-P1` (`stackhand.handles`).
- **A-02 (next — starts upon Root merge of `A-01`):** Implement A03–A05 (common dispatcher for all 4 roles, strict Pydantic validation against raw JSON values in `ollama_tool_calls`, priority-ordered diagnostic formatter matching all 5 verbatim canon examples in `validation-feedback.md` & `context-assembly.md`, quota accounting & `(consecutive_invalid, consecutive_quota_refusal)` streaks, and U02 journal event hooks).
  - Real `stackhand.inference` (`I-1`, `2493df8`) and real `stackhand.handles` (`H-P1`, `eb2e0c4`) are ALREADY merged in `main` — `A-02` will import and validate directly against both!
  - Check if `U-P1` (`stackhand.app`) has merged before launching `A-02`; if merged, also close `DC-A01-02b` (U01 projection integration) and wire real U02 event shapes in `A-02`.
- **A-03:** Needs A-01 + A-02, plus `I-1..I-4` (client, token counter, `run_turn`, scripted model), `U-P1..U-P2` (journal & session adapter), and `H06` descriptions (already in `H-P1`!).
- **A-04:** Needs A-01..A-03, `H-P2` (`H04` SSH preflight + type B handles), `H-P5` (type A handles), `U` events.
- **A-05 / A-06:** Needs `H-P2` (`insp.*`), `H-P6` (`H13` installer), `U-P1/U-P4/U-P5` (form admission & atomic server commit `U09`).
- **A-07:** Full acceptance with real components from I, H, U, and E eval contracts.

## Promises & Deferred Checks (with Revisit Triggers)

| ID | Description | Status | Reason Deferred | Revisit Trigger |
|---|---|---|---|---|
| `DC-A01-01` | Live Ollama render check (A-01 check row 10: `/api/show` `thinking.values` confirms `low`, `ModelInput` ↔ HTTP JSON ↔ actual Ollama render preserving thinking after `[Граф]` marker and user `reply`) | Open (Deferred) | Requires live L40 Ollama stand & Group I `I-5` | Execute when Group I completes `I-5` on L40 stand (does not block `A-02` per `A-01.md`) |
| `DC-A01-02a` | Integration of A02 context assembly with real `stackhand.inference` (`I-1`) and `stackhand.handles` (`H-P1`) | **Closed in `A-01` (`5fdf256`)** | — | Verified by `test_inference_integration_a02.py` and `test_handles_integration_a02.py` |
| `DC-A01-02b` | Integration re-verification of A02 allowlist projections with real SQLAlchemy `stackhand.app` U01 models/projections | Open (Deferred) | `U-P1` still in progress / not yet on `main@eb2e0c4` | Execute immediately after `U-P1` merges into `main` (in `A-02`) |

## Confirmed Merged Cross-Group Contracts
- **Group I (`I-1`, merged `main@2493df8`):** `from stackhand.inference import ModelInput, ModelConfig, PreparedRequest, Reply, Failure, NotSent, EngineMetrics, extract_engine_metrics, RequestPreparationError, AttemptClient, OllamaAttempt, prepare_request, decode_ollama_reply, RAW_TOOL_CALLS_KEY, REASONING_CONTENT_KEY, LOCAL_TOOL_CALL_IDS_KEY, local_tool_call_ids, is_local_tool_call_id`. Currently advancing to `I-2`.
- **Group H (`H-P1`, merged `main@eb2e0c4`):** `from stackhand.handles import CATALOG, HANDLES_BY_NAME, available, get_handle, normalize_tags, Observation, HandleError, HandleResult, validate_handle_arguments, ValidationContext, INSPECTOR_CHECKLIST, expected_checks, checklist_for_inspection`. Currently advancing to `H-P2`.
- **Group U (`U-P1`, in progress):** Implementing allowlist projections in `stackhand/app/servers.py` and journal events in `U-P1`; `U-P2` will consume `stackhand.agents.roles` wait/transition tables (`WAIT_ALLOWED_INPUTS`, `WAIT_VALID_TARGETS`, `ROLE_SPECS`, `GRAPH_SPECS`).

## Notifications to Send Once `A-01` Merges to `main`
- Notify Senior U (`848e266a-f518-46d9-a396-1b56b8155b2b`): `stackhand.agents` A01 role/wait/transition tables & `CardFields` merged for `U03` (`U-P2`).
- Notify Senior E (`2a8a7af9-cb50-49e1-8d56-0dad1e73db67`): `stackhand.agents` A01 `HISTORY_BOUNDARIES` & A02 `assemble_model_input` merged for `E03` isolation checks.
- Notify Senior I (`6f5202fa-d593-43ad-b178-c29e9bc2c642`) & Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`): `A-01` merged & live integration with `I-1` and `H-P1` verified green.

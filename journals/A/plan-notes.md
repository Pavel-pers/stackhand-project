# Group A — Plan Notes, Dependencies & Deferred Checks

## Upcoming Phases & Cross-Group Dependencies
- **A-01 (merged @ `4fdf7d4`):** Role capability tables, graph state, A02 context assembly.
- **A-02 (merged @ `fdc647a`):** Common 4-role dispatcher (`A03`), verbatim diagnostic formatter (`A04`), unified executor/quotas/streaks + `JournalStore` sink (`A05`). Closed `DC-A01-02b`.
- **A-03 (completed @ `03d1c13` on `main@de44c12`, awaiting merge):** Real LangGraph `StateGraph` work session (`A06`), full orchestrator dialog & quotas (`A09`), versioned Russian orchestrator prompt (`A13`), integrated live with `I-1..I-4` (incl. real `ScriptedAttemptClient` & GGUF `ContextBudgetGate`) and `U-P1..U-P3` (incl. `LangGraphSessionRunner`, `SessionManager`, `create_app`, live TCP `uvicorn` SSE, `JournalStore`, `SLI_SQL_QUERY`). Closed `DC-A02-01`.
- **A-04 (next — starts upon Root merge of `A-03`):** Implement `A07`, `A08`, `A14`:
  - `delegate` real pre-launch SSH check via merged `H-P2` `HostReader.before_delegate` (2 attempts × 5s pause; failure returns `HandleError(code="infra", subcode=...)` in parent `delegate` `ToolMessage` with `executed=True` and ZERO `agent.started` / child `run_id` / reads!).
  - Per-invocation `local_agent` LangGraph subgraph (`run_id` linked via `parent_call_id` to parent `delegate` `call_id`; empty history & fresh 20-read quota per invocation; shares parent session `SessionCallBudget` 100-POST ceiling via `runtime.py`'s `execute_role_turn`!).
  - Sequential multi-server polling & 4 escalation outcomes (`wrong_addressee`, `no_template`, `ambiguous`, `infra`; agent never retries `infra`).
  - Versioned Russian local-agent prompt `stackhand/agents/prompts/local_agent.md` (`A14`) aligned with `docs/canon/prompts/local-agent.md` & `handle-descriptions.md`, loaded via `load_local_agent_prompt()` / `load_role_prompt("local_agent")`.
  - Wire real `H-P1` catalog (`stackhand.handles.available("local", tags)`) + `H-P2` `HandleExecutor` (10 type B handles) + `H-P5` type A handles when merged (test fixtures for type A if `H-P5` is not yet on `main`).
- **A-05:** `A10`, `A11`, `A15`, `A16` — `add` graph inspector & curator cycles, card approval handoff, `recheck_install_rights` (`H-P2`), `inspector.md` & `curator.md` prompts.
- **A-06:** `A12` — Protected install node (`can_stop=false`), single-start consent, `H13` installer & `U09` atomic commit verification.
- **A-07:** `A17`, `A18` — End-to-end acceptance of both graphs with real I, H, U, and E contracts.

## Promises & Deferred Checks (with Revisit Triggers)

| ID | Description | Status | Reason Deferred | Revisit Trigger |
|---|---|---|---|---|
| `DC-A01-01` | Live Ollama render check (A-01 row 10: `/api/show` `thinking.values` confirms `low`, `ModelInput` ↔ HTTP JSON ↔ actual Ollama render preserving thinking after `[Граф]` and user `reply`) | Open (Deferred) | Requires live L40 Ollama stand & Group I `I-5` | Execute when Group I completes `I-5` on L40 stand |
| `DC-A01-02a` | A02 context assembly with real `stackhand.inference` (`I-1`) & `stackhand.handles` (`H-P1`) | **Closed in `A-01` (`5fdf256`)** | — | Verified |
| `DC-A01-02b` | A02 allowlist projections with real SQLAlchemy `stackhand.app` U01 `ServerRepository` & `deferred_raiseload=True` | **Closed in `A-02` (`0682512`)** | — | Verified |
| `DC-A02-01` | A-02 dispatcher wired into LangGraph `StateGraph` (`run_turn`, 100/400 POST budget, `interrupt()`/Stop, `I-4` `ScriptedAttemptClient`) | **Closed in `A-03` (`03d1c13`)** | — | Verified |
| `DC-A02-02` | Real SSH preflight (`H-P2` `before_delegate`), per-invocation local agent subgraph, and real handle execution (`HandleExecutor`) | Open (Planned) | By phase plan (`A-04` & `A-05` scope) | Close in Phases `A-04` and `A-05` |
| `DC-A03-01` | Live L40 Ollama `I05` calibration (A-03 row 14: local render & token count vs `prompt_eval_count` at 57,344 / 0 POST at 57,345 for specific digest) | Open (Deferred) | Requires live L40 Ollama stand (`I-5`) | Execute when Group I completes `I-5` on L40 stand |
| `DC-A03-02` | Live model dialogue quality eval for `A13` orchestrator prompt | Open (Deferred) | Model quality evaluated on real Qwen build | Execute in `I-5` / Group E live eval runs |
| `DC-A03-03` | `LangGraphSessionRunner` default `recursion_limit` bumped from 25 to `1000` (for 15-delegate / 40-read / 400-call runs) | **Confirmed with Senior U for `U-P4`** | Owned by Group U (`stackhand/app/graph_adapter.py`) | Verify on `U-P4` merge during `A-04` / `A-05` |

## Confirmed Merged Cross-Group Contracts (`main@de44c12`)
- **Group I (`I-1..I-4` merged):**
  - `I-1`/`I-2`: `ModelInput`, `ModelConfig`, `PreparedRequest`, `Reply`, `Failure`, `NotSent`, `TurnOutcome`, `EngineMetrics`, `prepare_request`, `decode_ollama_reply`, `RAW_TOOL_CALLS_KEY`, `REASONING_CONTENT_KEY`, `LOCAL_TOOL_CALL_IDS_KEY`, `local_tool_call_ids`, `ContextBudgetGate` (57,344 / 57,345).
  - `I-3`: `TurnRunner`, `run_turn`, `AdmissionRequest`, `AdmissionPermit`, `AttemptAdmission`, `SessionCallBudget.for_mode("work"|"add")`, `TurnContext` (accepts `"local_agent"`), `hash_prompt_instruction`, `JournalStoreTurnObserver`.
  - `I-4` (`I06`): `ScriptedAttemptClient`, `ScriptedStep`, `ScriptedProvenance`, `TurnContext.for_scripted(...)`, `ScriptedQueueExhaustedError`, `ScriptedQueueLeftoverError`, `make_scripted_tool_reply`, `make_scripted_raw_reply`, `make_scripted_failure`, `bind_scripted_context`, `stackhand.inference.scripted_examples`. Currently running `I-5` on L40 stand.
- **Group H (`H-P1` @ `eb2e0c4`, `H-P2` @ `f10af22`):**
  - `H-P1`: `CATALOG`, `HANDLES_BY_NAME`, `available`, `get_handle`, `normalize_tags`, `parse_iso_datetime`, `Observation`, `HandleError`, `HandleResult`, `validate_handle_arguments`, `ValidationContext`, `INSPECTOR_CHECKLIST`, `expected_checks`, `checklist_for_inspection`.
  - `H-P2`: `Connection`, `HostReader` (`await before_delegate`, `await recheck_install_rights`), `HandleExecutor().execute(...)`, `HostRuntimeContext`.
- **Group U (`U-P1..U-P3` merged):**
  - `ServerRepository`, `ServerRow`, `CardDraft`, `build_confirmation_card`, `JournalStore`, `SLI_SQL_QUERY`, `LangGraphSessionRunner` (bumping `recursion_limit=1000` in `U-P4`), `SessionRuntimeContext`, `SessionManager`, `create_app`, `replay`.
- **Group E (`E-F01..E-F02` merged):** `stackhand.eval.package` (203 executable v0.5 leaves / 290 variants).

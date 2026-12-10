# Group A — Plan Notes, Dependencies & Deferred Checks

## Upcoming Phases & Cross-Group Dependencies
- **A-01 (merged @ `4fdf7d4`):** Role capability tables, graph state, A02 context assembly.
- **A-02 (merged @ `fdc647a`):** Common 4-role dispatcher (`A03`), verbatim diagnostic formatter (`A04`), unified executor/quotas/streaks + `JournalStore` sink (`A05`). Closed `DC-A01-02b`.
- **A-03 (merged @ `5a87d6b`):** LangGraph `StateGraph` work session (`A06`), orchestrator dialog (`A09`), `orchestrator.md` (`A13`). Closed `DC-A02-01`.
- **A-04 (completed @ `abd0b89` on `main@4c7c1b8`, awaiting merge):** Real `H-P2` SSH preflight (`HostReader.before_delegate`) + `HandleExecutor` + `per-invocation` local agent `StateGraph` subgraph (`A07`), all 4 escalations (`A08`), versioned `local_agent.md` (`A14`) + CP1 date+time reinforcement in both `A13` & `A14`. Closed `DC-A03-03` (`LangGraphSessionRunner` `recursion_limit=1000`) and work-graph half of `DC-A02-02`!
- **A-05 (next — starts upon Root merge of `A-04`):** Implement `A10`, `A11`, `A15`, `A16`:
  - `add` graph (`build_add_graph`) on `StateGraph` with JSON-native state (`LANGGRAPH_STRICT_MSGPACK=true`), wired directly into `U-P2`/`U-P4` `LangGraphSessionRunner(add_graph=build_add_graph(deps))` & `SessionManager`!
  - Inspector cycle (`A10`): only after admitted form; 12 `insp.*` handles via real `H-P2` `HandleExecutor` (up to 40 reads), `ask-user` via separated `prepare_wait` → `interrupt()` (up to 10 questions), loss of SSH access to host → `inspection_access_lost` (distinct from single inaccessible read/missing component!), `submit(full-desc, tags, tags-full-desc)` → immutable `InspectorArtifact` handoff to curator (raw reads, dialog & thinking left behind!).
  - Curator cycle (`A11`): receives `artifact` + brief `others` (`[]` allowed), `QA` (up to 5 via `interrupt()`), `confirmation(short-desc, server-name, tags-short-desc)` (up to 3 attempts; re-checks install rights via real `H-P2` `HostReader.recheck_install_rights` before card publication; card published with `CardFields` & `wait_id` via separated `prepare_wait` → `wait_card` `interrupt()`!), `remark` (name/short-desc edits allowed; 3rd shown card remark enters `after_third_card_remark` branch where valid `confirmation` → `last_card` before 4th show & `QA` disabled), `deny` / `decline` / Stop before consent → close without install; `confirm` handed to injectable test receiver in `A-05` without host mutation (real protected install & commit connect in `A-06`!).
  - Shared 400-POST `SessionCallBudget` across inspector + curator (`runtime.py`'s `execute_role_turn`).
  - Tracked Russian prompts: `stackhand/agents/prompts/inspector.md` (`A15`) and `stackhand/agents/prompts/curator.md` (`A16`), registered in `load_role_prompt("inspector"|"curator")` with SHA-256 hashes in journal.
- **A-06:** `A12` — Protected install boundary (`can_stop=false`), single-start consent, real `H13` installer & `U09` atomic commit/reconcile/compensation (`U-P5` currently in progress!).
- **A-07:** `A17`, `A18` — End-to-end acceptance of both graphs with real I, H, U, and E contracts (including real `H-P5` Type A handles).

## Promises & Deferred Checks (with Revisit Triggers)

| ID | Description | Status | Reason Deferred | Revisit Trigger |
|---|---|---|---|---|
| `DC-A01-01` | Live Ollama render check (A-01 row 10: `/api/show` `thinking.values` confirms `low`, `ModelInput` ↔ HTTP JSON ↔ actual Ollama render preserving thinking after `[Граф]` and user `reply`) | Open (Deferred) | Requires live L40 Ollama stand & Group I `I-5` | Execute when Group I completes `I-5` on L40 stand |
| `DC-A01-02a` | A02 context assembly with real `stackhand.inference` (`I-1`) & `stackhand.handles` (`H-P1`) | **Closed in `A-01` (`5fdf256`)** | — | Verified |
| `DC-A01-02b` | A02 allowlist projections with real SQLAlchemy `stackhand.app` U01 `ServerRepository` & `deferred_raiseload=True` | **Closed in `A-02` (`0682512`)** | — | Verified |
| `DC-A02-01` | A-02 dispatcher wired into LangGraph `StateGraph` (`run_turn`, 100/400 POST budget, `interrupt()`/Stop, `I-4` `ScriptedAttemptClient`) | **Closed in `A-03` (`03d1c13`)** | — | Verified |
| `DC-A02-02a` | Real SSH preflight (`H-P2` `before_delegate`), per-invocation local agent subgraph, and real Type B `HandleExecutor` in work graph | **Closed in `A-04` (`abd0b89`)** | — | Verified on real AsyncSSH `FixtureHost` |
| `DC-A02-02b` | Real `insp.*` `HandleExecutor` & `recheck_install_rights` (`H-P2`) inside `add` graph | Open (Planned) | By phase plan (`A-05` scope) | Close in Phase `A-05` |
| `DC-A03-01` | Live L40 Ollama `I05` calibration (A-03 row 14: local render & token count vs `prompt_eval_count` at 57,344 / 0 POST at 57,345) | Open (Deferred) | Requires live L40 Ollama stand (`I-5`) | Execute when Group I completes `I-5` on L40 stand |
| `DC-A03-02` / `DC-A04-01` | Live model dialogue quality eval for `orchestrator.md` (`A13`) + `local_agent.md` (`A14`), incl. date+time+tz retention | Open (Deferred) | Evaluated on real L40 Qwen build + Codex judge | Re-verify in CP2 / Group E live eval runs |
| `DC-A03-03` | `LangGraphSessionRunner` default `recursion_limit=1000` verified on 15-delegate chain | **Closed in `A-04` (`abd0b89`)** | — | Verified via `SessionManager` + `LangGraphSessionRunner` (default 1000) |
| `DC-A04-02` | Replace Type A `FixtureHandleOverride` (`host.load_peaks`, `host.sched_jobs`) with real `H-P5` Telegraf history handles | Open (Deferred) | `H-P5` not yet implemented/merged | Re-verify once `H-P5` merges (in `A-07`) |

## Confirmed Merged Cross-Group Contracts (`main@4c7c1b8`)
- **Group I (`I-1..I-4` merged):** `ModelInput`, `prepare_request`, `ContextBudgetGate`, `TurnRunner`, `SessionCallBudget`, `JournalStoreTurnObserver`, `hash_prompt_instruction`, `ScriptedAttemptClient` (`I06`). Currently running `I-5` on L40 stand.
- **Group H (`H-P1..H-P2` merged):** `CATALOG`, `available`, `Observation`, `HandleError`, `validate_handle_arguments`, `INSPECTOR_CHECKLIST`, `Connection`, `HostReader` (`before_delegate`, `recheck_install_rights`), `HandleExecutor`, `HostRuntimeContext`. Currently running `H-P3` (`H05`).
- **Group U (`U-P1..U-P4` merged):** `ServerRepository`, `JournalStore`, `SLI_SQL_QUERY`, `LangGraphSessionRunner(recursion_limit=1000)`, `SessionManager`, `create_app`, `H04PreflightChecker`, React SPA (S00–S07). Currently running `U-P5` (`U08`, `U09` atomic install/commit for `A-06`).
- **Group E (`E-F01..E-F03` merged):** `stackhand.eval.package`, unified `stackhand-eval` CLI, Codex CLI judge, `scoring.py`.

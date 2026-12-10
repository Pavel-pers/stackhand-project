# Group A — Plan Notes, Dependencies & Deferred Checks

## Upcoming Phases & Cross-Group Dependencies
- **A-01..A-05 (merged through `main@11fd6ea`):** Role table, state, A02 context assembly, A03–A05 dispatcher/feedback/executor, A06/A09/A13 work graph & orchestrator prompt, A07/A08/A14 SSH preflight + local agent subgraph + escalations + `local_agent.md`, A10/A11/A15/A16 add graph inspector/curator cycles & `inspector.md`/`curator.md`.
- **A-06 (completed @ `c60678f` on `main@a385461`, awaiting merge):** `A12` protected install & commit boundary (`install_toolkit` → `save_server` nodes with 0 model calls, `RD-005` 120s/60s timeouts, `U-P5` `validate_install_receipt`/`reconcile_commit`/`reconcile_interrupted_intent` interop, live TCP `uvicorn` SSE disconnect during protected install) + proactive `H-P5` `type_a_handler` precedence guard. Closed `DC-A05-01`!
- **A-07 (next — FINAL Group A phase, starts upon Root merge of `A-06`):** Implement `A17` (multi-turn work context acceptance: target switching, period switching, host failure after first success + fresh agent re-run, all rejection classes, journal correlation) and `A18` (full add → remark → confirm → install → commit → first backup work question + cancel/deny/last_card + `U-P6` `ServerDeletionService` delete & re-add + process-loss clean restart + wait-point graph state handoff to Group E!).
  - Check whether `H-P5` (Type A history handles) and `H-P6` (`H13` installer + `H14` remover) have merged into `main` when launching `A-07`: wire real `H-P5` Type A handles & real `H-P6` `H13`/`H14` if merged, closing `DC-A04-02` and `DC-A06-01`!

## Promises & Deferred Checks (with Revisit Triggers)

| ID | Description | Status | Reason Deferred | Revisit Trigger |
|---|---|---|---|---|
| `DC-A01-01` | Live Ollama render check (A-01 row 10: `/api/show` `thinking.values`, `low`, thinking retention after `[Граф]` & `reply`) | **Closed via `I-5` (`main@d6dd5ad`)** | — | Verified PASS 5/5 on `stackhand-qwen38-27b:q8` |
| `DC-A01-02a` | A02 context assembly with real `stackhand.inference` (`I-1`) & `stackhand.handles` (`H-P1`) | **Closed in `A-01` (`5fdf256`)** | — | Verified |
| `DC-A01-02b` | A02 allowlist projections with real SQLAlchemy `U-P1` `ServerRepository` & `deferred_raiseload=True` | **Closed in `A-02` (`0682512`)** | — | Verified |
| `DC-A02-01` | A-02 dispatcher wired into LangGraph `StateGraph` (`run_turn`, 100/400 POST, `interrupt()`/Stop, `I-4` `ScriptedAttemptClient`) | **Closed in `A-03` (`03d1c13`)** | — | Verified |
| `DC-A02-02a` | Real SSH preflight (`H-P2` `before_delegate`), `per-invocation` local agent subgraph & Type B `HandleExecutor` in work graph | **Closed in `A-04` (`abd0b89`)** | — | Verified on AsyncSSH `FixtureHost` |
| `DC-A02-02b` | Real `insp.*` `HandleExecutor` & `recheck_install_rights` (`H-P2`) inside `add` graph | **Closed in `A-05` (`c033749`)** | — | Verified on AsyncSSH `FixtureHost` |
| `DC-A03-01` | Live L40 Ollama `I05` calibration (A-03 row 14: `57,344 == 57,344`, 0-char render diff) | **Closed via `I-5` (`main@d6dd5ad`)** | — | Verified 12/12 calls on `stackhand-qwen38-27b:q8` |
| `DC-A03-03` | `LangGraphSessionRunner` default `recursion_limit=1000` verified on 15-delegate chain | **Closed in `A-04` (`abd0b89`)** | — | Verified via `SessionManager` + `LangGraphSessionRunner` |
| `DC-A05-01` | Wire `add_graph.py` to protected `install_toolkit` → `save_server` over `U-P5` `U09` primitives (`RD-005` 120s/60s) | **Closed in `A-06` (`c60678f`)** | — | Verified (710/710 repo green!) |
| `DC-A06-01` | A-06 Row 12: Live stand VM mid-install rollback with real `H13` & before/after host inventory + SQLite | Open (Deferred) | Requires `H-P6` (`H13`) & stand VM | Execute once `H-P6` merges / in `A-07` stand run |
| `DC-A04-02` | Replace Type A `FixtureHandleOverride` (`host.load_peaks`, `host.sched_jobs`, `host.backup_files`) with real `H-P5` Telegraf history handles | Open (Deferred) | `H-P5` not yet merged | Close in `A-07` once `H-P5` merges |
| `DC-A03-02` / `DC-A04-01` / `DC-A05-02` | Live L40 Qwen3.8 + Codex judge quality eval of all 4 tracked prompts (`orchestrator.md`, `local_agent.md`, `inspector.md`, `curator.md`) | Open (Deferred) | Evaluated on real L40 model + Codex judge | Re-verify in CP2/CP3 / Group E live eval runs & `A-07` |

## Confirmed Merged Cross-Group Contracts (`main@a385461`)
- **Group I (`I-1..I-5`, `I-6 Part 1` merged):** `ModelInput`, `prepare_request`, `ContextBudgetGate`, `TurnRunner`, `SessionCallBudget`, `JournalStoreTurnObserver`, `hash_prompt_instruction`, `ScriptedAttemptClient` (`I06`), live L40 stand reports, `I11/I12` baseline analyzer.
- **Group H (`H-P1..H-P4` merged):** `CATALOG` (all 36 schemas with `$ref` inlined for Ollama `v0.40.21`), `available`, `Observation`, `HandleError`, `validate_handle_arguments`, `INSPECTOR_CHECKLIST`, `Connection`, `HostReader`, `HandleExecutor`, `HostRuntimeContext`, `H05` probe (`RD-005`: 120s/60s), `H07` 17-`src` Telegraf profiles & coverage engine.
- **Group U (`U-P1..U-P6` merged; standing by for `U-P7`):** `ServerRepository` (incl. `is_server_id_retired`), `JournalStore`, `SLI_SQL_QUERY`, `LangGraphSessionRunner(recursion_limit=1000)`, `SessionManager`, `create_app`, `H04PreflightChecker`, React SPA (S00–S07), `stackhand.app.install` (`InstallCommitCoordinator`, `validate_install_receipt`, `reconcile_interrupted_intent`, `H04RightsRechecker`, `ReconcilableToolkitInstaller`, guarded `compensate_install`, RD-005 `120.0`/`60.0`), and `stackhand.app.removal` (`ServerDeletionService`, `AppServices.deletion`).
- **Group E (`E-F01..E-F04` merged):** `stackhand.eval.package`, unified `stackhand-eval` CLI, Codex CLI judge, `scoring.py`, live stand fixtures & synthetic history generator.

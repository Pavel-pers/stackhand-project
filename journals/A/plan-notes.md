# Group A — Plan Notes, Dependencies & Deferred Checks

## Upcoming Phases & Cross-Group Dependencies
- **A-01..A-04 (merged through `main@6ac1ce4`):** Role capability table, state models, A02 context assembly, A03–A05 dispatcher/feedback/executor, A06/A09/A13 work graph & orchestrator prompt, A07/A08/A14 SSH preflight + `per-invocation` local agent subgraph + 4 escalations + `local_agent.md` prompt.
- **A-05 (completed @ `c033749` on `main@d6dd5ad`, awaiting merge):** `add` graph inspector & curator cycles (`A10`, `A11`), tracked Russian `inspector.md` (`A15`) & `curator.md` (`A16`), real `H-P2` `insp.*` + `recheck_install_rights`, `U-P1..U-P4` preflight/session/card integration, test `ConsentReceiver` handoff without host mutation, and `$defs`-agnostic `Window` compatibility for Group H. Closed `DC-A02-02b`.
- **A-06 (next — starts upon Root merge of `A-05`):** Implement `A12` (Protected install boundary, single-start consent, commit verification & reconciliation):
  - Wire `add_graph.py`'s `handle_consent` / `ConsentReceiver` directly to **`U-P5` `stackhand.app.install.InstallCommitCoordinator`** (already merged on `main@8d5f9e1`!) and **`H-P6` `H13` toolkit installer** (or `ReconcilableToolkitInstaller` protocol if `H-P6` runs in parallel!).
  - Strictly enforce **`RD-005` official timeouts (`DEFAULT_INSTALL_TIMEOUT_S = 120.0`, `DEFAULT_ROLLBACK_TIMEOUT_S = 60.0`)**, completely decoupled from 30 s handle timeout!
  - Verify duplicate `confirm` delivery (1 install start, same receipt), `Stop` during card wait vs blocked `Stop`/`replace` after `confirm` (`can_stop=false`), `ready` → atomic commit → `added`, `failed_clean` / `failed_residual` → `install_failed` (with residual warning), `unknown` → reconcile same operation without re-installing, post-`ready` lost SQLite commit → `reconcile_commit` (`added` on own row; compensation + `internal_error` ONLY on proven absence without foreign IP conflict!).
- **A-07 (final Group A phase):** `A17`, `A18` — End-to-end acceptance of work + add graphs with real I, H (incl. `H-P5` Type A handles & `H-P6` H13/H14), U (`U-P6` deletion + re-add), and E eval contracts.

## Promises & Deferred Checks (with Revisit Triggers)

| ID | Description | Status | Reason Deferred | Revisit Trigger |
|---|---|---|---|---|
| `DC-A01-01` | Live Ollama render check (A-01 row 10: `/api/show` `thinking.values`, `low`, thinking retention after `[Граф]` & `reply`) | **Closed via `I-5` (`main@d6dd5ad`)** | — | Verified PASS 5/5 on `stackhand-qwen38-27b:q8` (`RENDERER qwen3.8`) |
| `DC-A01-02a` | A02 context assembly with real `stackhand.inference` (`I-1`) & `stackhand.handles` (`H-P1`) | **Closed in `A-01` (`5fdf256`)** | — | Verified |
| `DC-A01-02b` | A02 allowlist projections with real SQLAlchemy `U-P1` `ServerRepository` & `deferred_raiseload=True` | **Closed in `A-02` (`0682512`)** | — | Verified |
| `DC-A02-01` | A-02 dispatcher wired into LangGraph `StateGraph` (`run_turn`, 100/400 POST, `interrupt()`/Stop, `I-4` `ScriptedAttemptClient`) | **Closed in `A-03` (`03d1c13`)** | — | Verified |
| `DC-A02-02a` | Real SSH preflight (`H-P2` `before_delegate`), `per-invocation` local agent subgraph & Type B `HandleExecutor` in work graph | **Closed in `A-04` (`abd0b89`)** | — | Verified on AsyncSSH `FixtureHost` |
| `DC-A02-02b` | Real `insp.*` `HandleExecutor` & `recheck_install_rights` (`H-P2`) inside `add` graph | **Closed in `A-05` (`c033749`)** | — | Verified on AsyncSSH `FixtureHost` |
| `DC-A03-01` | Live L40 Ollama `I05` calibration (A-03 row 14: `57,344 == 57,344`, 0-char render diff) | **Closed via `I-5` (`main@d6dd5ad`)** | — | Verified 12/12 calls on `stackhand-qwen38-27b:q8` |
| `DC-A03-03` | `LangGraphSessionRunner` default `recursion_limit=1000` verified on 15-delegate chain | **Closed in `A-04` (`abd0b89`)** | — | Verified via `SessionManager` + `LangGraphSessionRunner` |
| `DC-A05-01` | Wire `add_graph.py` `handle_consent` / `ConsentReceiver` to real `U-P5` `InstallCommitCoordinator` + `H13` installer (`RD-005` 120s/60s) | Open (Next) | By phase plan (`A-06` scope) | Close in Phase `A-06` |
| `DC-A04-02` | Replace Type A `FixtureHandleOverride` (`host.load_peaks`, `host.sched_jobs`) with real `H-P5` Telegraf history handles | Open (Deferred) | `H-P5` not yet merged | Re-verify once `H-P5` merges (in `A-07`) |
| `DC-A03-02` / `DC-A04-01` / `DC-A05-02` | Live L40 Qwen3.8 + Codex judge quality eval of all 4 tracked prompts (`orchestrator.md`, `local_agent.md`, `inspector.md`, `curator.md`) | Open (Deferred) | Evaluated on real L40 model + Codex judge | Re-verify in CP2 / Group E live eval runs & `A-07` |

## Confirmed Merged Cross-Group Contracts (`main@d6dd5ad`)
- **Group I (`I-1..I-5`, `I-6 Part 1` merged):** `ModelInput`, `prepare_request`, `ContextBudgetGate`, `TurnRunner`, `SessionCallBudget`, `JournalStoreTurnObserver`, `hash_prompt_instruction`, `ScriptedAttemptClient` (`I06`), live L40 stand reports (`stackhand-qwen38-27b:q8` compatible; `qwen36-35b-a3b` incompatible), `I11/I12` baseline analyzer.
- **Group H (`H-P1..H-P3` merged; `H-P4` in progress):** `CATALOG`, `available`, `Observation`, `HandleError`, `validate_handle_arguments`, `INSPECTOR_CHECKLIST`, `Connection`, `HostReader` (`before_delegate`, `recheck_install_rights`), `HandleExecutor`, `HostRuntimeContext`, `H05` probe data (`RD-005`: 120s install / 60s rollback).
- **Group U (`U-P1..U-P5` merged; `U-P6` in progress):** `ServerRepository`, `JournalStore`, `SLI_SQL_QUERY`, `LangGraphSessionRunner(recursion_limit=1000)`, `SessionManager`, `create_app`, `H04PreflightChecker`, React SPA (S00–S07), AND `stackhand.app.install` (`InstallCommitCoordinator`, `execute_confirmed_install`, `reconcile_interrupted_intent`, `validate_install_receipt`, `H04RightsRechecker`, `ReconcilableToolkitInstaller`, RD-005 `120.0`/`60.0` constants).
- **Group E (`E-F01..E-F04` merged):** `stackhand.eval.package`, unified `stackhand-eval` CLI, Codex CLI judge, `scoring.py`, live stand fixtures.

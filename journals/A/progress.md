# Group A — Progress Journal

## Current Status
- **Active Phase:** `A-06` — **Completed & Ready for Merge into `main`** (awaiting Root Agent merge & go-ahead for final Group A Phase **`A-07`**!)
- **Code Branch:** `group-A-code` @ `c60678f` (cleanly merged with `main@a385461`)
- **Docs Branch:** `group-A-docs` (journals committed for `A-06`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo at merge, `ruff` & `mypy` clean |
| `A-02` | A03–A05 | **Merged** (`fdc647a`) | `0682512` | `dc498df` | 110/110 Group A, 383/383 repo at merge, `ruff` & `mypy` clean; closed `DC-A01-02b` |
| `A-03` | A06, A09, A13 | **Merged** (`5a87d6b`) | `03d1c13` | `de44c12` | 144/144 Group A, 466/466 repo at merge, `ruff` & `mypy` clean; closed `DC-A02-01` |
| `A-04` | A07, A08, A14 | **Merged** (`6ac1ce4`) | `abd0b89` | `4c7c1b8` | 170/170 Group A, full repo green, `ruff` & `mypy` clean; closed `DC-A03-03` & `DC-A02-02a` |
| `A-05` | A10, A11, A15, A16 | **Merged** (`11fd6ea`) | `c033749` | `d6dd5ad` | 201/201 Group A, 617/617 full repo, `ruff` & `mypy` clean; closed `DC-A02-02b` |
| `A-06` | A12 | **Completed (awaiting merge)** | `c60678f` | `a385461` | **236/236 Group A** (35 new tests incl. `H-P5` `type_a_handler` precedence guard), **710/710 full repo** (0 failed, 0 skipped!), `ruff` & `mypy` clean across 49 files; closed `DC-A05-01` |
| `A-07` | A17, A18 | Next (Final Group A Phase!) | — | — | End-to-end acceptance of work + add graphs (`A17`, `A18`), delete+re-add, wait-point handoffs to E |

## Verified vs Deferred Checks (Cumulative through Phase A-06)
- **Verified (Real Components):**
  - **A-01..A-05 (201 tests):** 100% passing (including `H-P4` `$defs`-inlining compatibility verified directly against `main@a385461`).
  - **A-06 (34 new tests; total 235/235 in `pytests/agents/`, 709/709 full repo, `ruff` & `mypy` clean across 49 files):**
    - Landmark + all 11 local check rows of `docs/plans/A/A-06.md`.
    - Two genuinely separated protected LangGraph nodes (`wait_card` → `install_toolkit` → `save_server` → `END`, both with 0 model calls, `LANGGRAPH_STRICT_MSGPACK=true` clean, 0 SSH keys in state/events/SSE/journal, 0 circular imports across all 4 subprocess import orders).
    - Full `RD-005` timeouts (`DEFAULT_ADD_INSTALL_TIMEOUT_S = 120.0`, `DEFAULT_ADD_ROLLBACK_TIMEOUT_S = 60.0`), strictly decoupled from `30.0 s` handle timeout.
    - Real `U-P1..U-P6`: SQLite `ServerRepository` (`BEGIN IMMEDIATE` + independent `NullPool` `reconcile_commit`), `JournalStore` (incl. JSON app-log fallback on SQLite outage), `H04PreflightChecker`, `H04RightsRechecker`, `validate_install_receipt` (incl. `portal` dual `input="front"` + `input="api"`, duplicate `front` rejection, foreign IDs, contradictory `ready`), `InstallManifestSpec`, `InstallCommitCoordinator.reconcile_interrupted_intent` interop (`install_started=False`), `LangGraphSessionRunner`, `SessionManager`, FastAPI `create_app`, and live TCP `uvicorn` SSE disconnect during protected install (`can_stop=false`, 409 on Stop & replace).
    - Real `H-P1..H-P4` SSH/SFTP (`FixtureHost`, `Connection`, `HostReader.recheck_install_rights`, `HandleExecutor`, `$ref`-inlined schemas) & `I-1..I-6 Pt1` (`TurnRunner`, `ContextBudgetGate`, `ScriptedAttemptClient` + `.assert_complete()`).
- **Test Doubles Used in A-06:**
  - `ScriptedReconcilableInstaller` / `PlainNonReconcilableInstaller` (deterministic H13 contract doubles for barriers, `failed_clean`, `failed_residual`, timeouts, `unknown` reconcile, compensation).
  - `ScriptedAttemptClient` (`I06`) for inspector/curator turns up to card confirmation.
  - `commit_hook` fault injection for lost commit response, rollback, `UnsettledCommitTransactionError`, concurrent foreign-IP row, and SQLite file outage.
- **Deferred Checks (with Triggers):**
  - `DC-A06-01` (A-06 Check Row 12): Live stand VM rollback test with real `H13` failing mid-install after writing its own Telegraf config and verifying before/after host inventory + SQLite. **Trigger:** merge of `H-P6` (`H13`) & stand e2e run in `A-07`.
  - `DC-A04-02`: Replace Type A `FixtureHandleOverride` with real `H-P5` Telegraf history handles. **Trigger:** `H-P5` merge / `A-07`.
  - `DC-A03-02` / `DC-A04-01` / `DC-A05-02`: Live L40 Qwen3.8 + Codex judge quality evaluation of all 4 tracked prompts (`orchestrator.md`, `local_agent.md`, `inspector.md`, `curator.md`). **Trigger:** CP2/CP3 / Group E live eval runs & `A-07`.

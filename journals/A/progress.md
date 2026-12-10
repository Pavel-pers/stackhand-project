# Group A — Progress Journal

## Current Status
- **Active Phase:** `A-05` — **Completed & Ready for Merge into `main`** (awaiting Root Agent merge & go-ahead for `A-06`)
- **Code Branch:** `group-A-code` @ `c033749` (cleanly fast-forward on `main@d6dd5ad`)
- **Docs Branch:** `group-A-docs` (journals committed for `A-05`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo at merge, `ruff` & `mypy` clean; real `I-1` & `H-P1` verified |
| `A-02` | A03–A05 | **Merged** (`fdc647a`) | `0682512` | `dc498df` | 110/110 Group A, 383/383 repo at merge (`e710eb4`), `ruff` & `mypy` clean; closed `DC-A01-02b` |
| `A-03` | A06, A09, A13 | **Merged** (`5a87d6b`) | `03d1c13` | `de44c12` | 144/144 Group A, 466/466 repo at merge (`c4a45cb`), `ruff` & `mypy` clean; closed `DC-A02-01` |
| `A-04` | A07, A08, A14 | **Merged** (`6ac1ce4`) | `abd0b89` | `4c7c1b8` | 170/170 Group A, full repo green on `main@6ac1ce4`, `ruff` & `mypy` clean; closed `DC-A03-03` & `DC-A02-02a` |
| `A-05` | A10, A11, A15, A16 | **Completed (awaiting merge)** | `c033749` | `d6dd5ad` | **201/201 Group A** (31 new A-05 tests), **617/617 full repo** (0 failed, 0 skipped!), `ruff` & `mypy` clean across 45 files; closed `DC-A02-02b` + delivered `$defs`-agnostic `Window` compat for Group H |
| `A-06` | A12 | Next | — | — | Protected install node (`can_stop=false`), single-start consent, `RD-005` 120s/60s, real `H13` installer + `U09` `InstallCommitCoordinator` |
| `A-07` | A17, A18 | Planned | — | — | End-to-end acceptance of work & add graphs with real I, H, U, E |

## Verified vs Deferred Checks (Cumulative through Phase A-05)
- **Verified (Real Components):**
  - **A-01..A-04 (170 tests):** 100% passing (2 legacy prompt tests updated from unregistered `"inspector"`/`"curator"` to unknown `"unknown"` now that all 4 canonical roles are registered!).
  - **A-05 (31 new tests; total 201/201 in `pytests/agents/`, 617/617 full repo, `ruff` & `mypy` clean across 45 files):**
    - All 15 check rows of `docs/plans/A/A-05.md` + full orientation scenario + Row 16 (`LANGGRAPH_STRICT_MSGPACK=true`, shared 400-POST ceiling across inspector & curator, `$defs`/inline/`["object","null"]` `Window` compat, 4 subprocess circular-import checks).
    - Real `H-P1`/`H-P2`: `INSPECTOR_CHECKLIST`, `available("inspector")` (12 `insp.*`), `HandleExecutor`, `HostReader.recheck_install_rights` over real AsyncSSH `FixtureHost`, `Connection`, `HostRuntimeContext`.
    - Real `U-P1..U-P4`: SQLite `ServerRepository` (`build_curator_projection`, `find_by_ip`), `JournalStore` (`record_add_step`, `assert_no_secrets`, `ModelDispatchValidationRow`), `H04PreflightChecker`, `LangGraphSessionRunner(add_graph=...)`, `SessionManager`, FastAPI `create_app`.
    - Real `I-1..I-4`: `TurnRunner`, `SessionCallBudget.for_mode("add")` (400 ceiling), GGUF `ContextBudgetGate`, `hash_prompt_instruction`, `ScriptedAttemptClient` + `assert_complete()`.
    - Tracked Russian prompts for all 4 roles (`orchestrator.md`, `local_agent.md`, `inspector.md`, `curator.md`) registered in `load_role_prompt(...)`.
- **Test Doubles Used in A-05:**
  - `FixtureHost` (in-process AsyncSSH/SFTP server) for real SSH/`insp.*`/`recheck_install_rights` without remote VMs.
  - `ScriptedAttemptClient` (`I06`, strict `assert_complete()`) for deterministic multi-role turn sequences.
  - `monkeypatch` on `asyncio.sleep` for instant verification of exact 5.0s SSH retry delay.
  - Injectable test `ConsentReceiver` (with `asyncio.Event` barrier in Row 13) capturing `AddConsentPayload` without host install, SQLite write, or `added` outcome (real install & commit belong to `A-06`).
- **Deferred Checks (with Triggers):**
  - `DC-A05-01`: Wire `ConsentReceiver` / `handle_consent` to real `H13` toolkit installer + `U09` `InstallCommitCoordinator` (`RD-005` 120s install / 60s rollback), single-start consent, commit reconciliation & rollback. **Trigger:** Phase `A-06` (`A12`).
  - `DC-A03-02` / `DC-A04-01` / `DC-A05-02`: Live L40 Qwen3.8 + Codex judge quality evaluation of all 4 tracked prompts (`orchestrator.md`, `local_agent.md`, `inspector.md`, `curator.md`). **Trigger:** CP2 / Group E live eval runs & `A-07`.
  - `DC-A04-02`: Replace Type A `FixtureHandleOverride` with real `H-P5` Telegraf history handles. **Trigger:** `H-P5` merge / `A-07`.

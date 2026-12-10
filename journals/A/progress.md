# Group A — Progress Journal

## Current Status
- **Active Phase:** `A-04` — **Completed & Ready for Merge into `main`** (awaiting Root Agent merge & go-ahead for `A-05`)
- **Code Branch:** `group-A-code` @ `abd0b89` (cleanly fast-forward on `main@4c7c1b8`)
- **Docs Branch:** `group-A-docs` (journals committed for `A-04`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo at merge, `ruff` & `mypy` clean; real `I-1` & `H-P1` verified |
| `A-02` | A03–A05 | **Merged** (`fdc647a`) | `0682512` | `dc498df` | 110/110 Group A, 383/383 repo at merge (`e710eb4`), `ruff` & `mypy` clean; closed `DC-A01-02b` |
| `A-03` | A06, A09, A13 | **Merged** (`5a87d6b`) | `03d1c13` | `de44c12` | 144/144 Group A, 466/466 repo at merge (`c4a45cb`), `ruff` & `mypy` clean; closed `DC-A02-01` |
| `A-04` | A07, A08, A14 | **Completed (awaiting merge)** | `abd0b89` | `4c7c1b8` | 170/170 Group A (26 new A-04 tests), 498/498 Python tests across all groups + CP1 vertical slice green, `ruff` & `mypy` clean across 38 files; closed `DC-A03-03` and work-graph half of `DC-A02-02` |
| `A-05` | A10, A11, A15, A16 | Next | — | — | Inspector & curator cycles, card approval handoff, `recheck_install_rights` (`H-P2`), `inspector.md` & `curator.md` prompts |
| `A-06` | A12 | Planned | — | — | Protected install boundary, single-start consent, commit verification (`H13`, `U09`) |
| `A-07` | A17, A18 | Planned | — | — | End-to-end acceptance of work & add graphs |

## Verified vs Deferred Checks (Cumulative through Phase A-04)
- **Verified (Real Components):**
  - **A-01..A-03 (144 tests):** 100% passing (including CP1 date+time reinforcement in `orchestrator.md`).
  - **A-04 (26 new tests; total 170/170 in `pytests/agents/`, `ruff` & `mypy` clean across 38 files):**
    - All 13 check rows of `docs/plans/A/A-04.md` + `A14` prompt (`stackhand/agents/prompts/local_agent.md`) + CP1 date+time+timezone rule in BOTH `orchestrator.md` and `local_agent.md`.
    - Real `langgraph.graph.StateGraph` `per-invocation` `local_agent` subgraph inheriting parent `InMemorySaver` and passing `LANGGRAPH_STRICT_MSGPACK=true` with 0 warnings.
    - Real `H-P2` `Connection` + `HostReader.before_delegate` (2 attempts × 5s default retry delay, 0 sudo, auth fail & refused port) + real `H-P2` `HandleExecutor` (`host.now_resources`, `docker.now_containers`, `docker.log_excerpt`, `infra/permission-denied`, `validate_handle_arguments` `invalid-param` on reversed window) over real in-process AsyncSSH `FixtureHost`.
    - Real `U-P1..U-P4`: SQLite `ServerRepository` (confirming immutable passport & SSH key isolation), SQLite `JournalStore` (`agent.started`, `agent.finished`, `tool.*`, `prompt_hash`, `ModelDispatchValidationRow` even on mid-subgraph 100th-send close, `extract_replay_tool_record`), `SessionManager` + `LangGraphSessionRunner` with default `recursion_limit=1000` running 15 sequential delegates + 16th rejected before SSH (**closing `DC-A03-03`**!).
    - Real `I-4` `ScriptedAttemptClient` (`assert_complete()`) + `TurnRunner` + shared 100-POST `SessionCallBudget` + `ContextBudgetGate` + `pytests/integration/test_cp1_vertical_slice.py`.
- **Test Doubles Used in A-04:**
  - `stackhand.inference.ScriptedAttemptClient` (`I06`, strict `.assert_complete()`) for deterministic multi-role turn sequences.
  - Local in-process AsyncSSH server (`pytests/handles/_ssh_fixture.py` `FixtureHost`) for real SSH transport and `H-P2` Type B execution without remote VMs.
  - `FixtureHandleOverride` / `TypeAHandleHook` (`is_fixture=True`) for Type A historical handles (`host.load_peaks`, `host.sched_jobs`) pending `H-P5`.
- **Deferred Checks (with Triggers):**
  - `DC-A01-01` & `DC-A03-01`: Live L40 Ollama verification (A-01 row 10 & A-03 row 14). **Trigger:** Group I `I-5` on L40 stand.
  - `DC-A03-02` & `DC-A04-01`: Live model quality evaluation of `orchestrator.md` (`A13`) + `local_agent.md` (`A14`) (including verifying date+time+timezone retention on real L40 Qwen + Codex judge). **Trigger:** CP2 / Group E live eval runs.
  - `DC-A04-02`: Replace `FixtureHandleOverride` for Type A historical handles with real `H-P5` implementations. **Trigger:** `H-P5` merge into `main` (re-verify in `A-07`).
  - `DC-A02-02b`: Real `insp.*` execution (`H-P2` `HandleExecutor`) & `recheck_install_rights` inside `add` graph. **Trigger:** Phase `A-05`.
  - Note: `pytests/app/test_frontend_integration.py::test_u_p4_t01_fastapi_serves_built_spa_with_rest_and_sse` requires gitignored `frontend/dist` (`npm run build`) not built inside `coder-A`; verified in main workspace on merge.

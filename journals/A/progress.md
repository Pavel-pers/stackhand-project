# Group A — Progress Journal

## Current Status
- **Active Phase:** `A-03` — **Completed & Ready for Merge into `main`** (awaiting Root Agent merge & go-ahead for `A-04`)
- **Code Branch:** `group-A-code` @ `03d1c13` (cleanly fast-forward on `main@de44c12`)
- **Docs Branch:** `group-A-docs` (journals committed for `A-03`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo at merge, `ruff` & `mypy` clean; real `I-1` & `H-P1` verified |
| `A-02` | A03–A05 | **Merged** (`fdc647a`) | `0682512` | `dc498df` | 110/110 Group A, 383/383 repo at merge (`e710eb4`), `ruff` & `mypy` clean; closed `DC-A01-02b` on real `U-P1` `ServerRepository` + `JournalStore` |
| `A-03` | A06, A09, A13 | **Completed (awaiting merge)** | `03d1c13` | `de44c12` | 144/144 Group A (34 new A-03 tests), **448/448 full repo** (incl. `test_openapi_ts.py`, `U-P3`, `I-4`), `ruff` & `mypy` clean across 32 files; closed `DC-A02-01` |
| `A-04` | A07, A08, A14 | Next | — | — | `delegate` SSH preflight (`H-P2`), per-invocation local agent subgraph, 4 escalations, versioned `local-agent.md` prompt |
| `A-05` | A10, A11, A15, A16 | Planned | — | — | Inspector & curator cycles, card approval handoff, inspector & curator prompts |
| `A-06` | A12 | Planned | — | — | Protected install boundary, single-start consent, commit verification |
| `A-07` | A17, A18 | Planned | — | — | End-to-end acceptance of work & add graphs |

## Verified vs Deferred Checks (Cumulative through Phase A-03)
- **Verified (Real Components):**
  - **A-01 (47 tests)** & **A-02 (63 tests):** 100% untouched & passing.
  - **A-03 (34 new tests; total 144/144 in `pytests/agents/`, 448/448 full repo, `ruff` & `mypy` clean across 32 files):**
    - All A-03 check table rows **1–13 and 15–16** + orientation scenario ("Что грузит сайт сейчас?" with 2 same-name servers, IP disambiguation, CPU 24% / `worker`).
    - Real `langgraph.graph.StateGraph` + `InMemorySaver` + `interrupt()`/`Command(resume=...)` verified under `LANGGRAPH_STRICT_MSGPACK=true` with 0 warnings.
    - Real Group I (`I-1..I-4`): `prepare_request`, GGUF `ContextBudgetGate(QWEN38_27B_PROFILE)` at exact `57,344` / `57,345` boundaries, `TurnRunner`, `SessionCallBudget` (100 `work` & 400 `add` ceilings + priority of `model_limit` over 3rd invalid streak), `JournalStoreTurnObserver`, `hash_prompt_instruction`, AND real `I-4` `ScriptedAttemptClient` (`ScriptedProvenance`, `assert_complete()`, exhaustion & leftover enforcement).
    - Real Group U (`U-P1..U-P3`): SQLite `ServerRepository`, `JournalStore` + `ModelDispatchValidationRow` + `ev` / `SLI_SQL_QUERY`, `LangGraphSessionRunner`, `SessionManager`, FastAPI `create_app` + real TCP `uvicorn` REST/SSE disconnect resilience, idempotent `reply`, and stale `wait_id` 409.
    - Tracked Russian orchestrator prompt `stackhand/agents/prompts/orchestrator.md` (`A13`) with 0 internal handle names (`\b(?:host|web|docker|insp)\.[a-z_]+`), SHA-256 hash stored in journal, and pure Russian status events.
- **Test Doubles Used in A-03:**
  - Finite-queue scripted model (`stackhand.inference.ScriptedAttemptClient` and `helpers_a03.ScriptedAttemptClient`) marked `is_fixture=True` over real `prepare_request` (0 HTTP calls; strict exhaustion & leftover checks).
  - Injectable `DelegateHandler` stubbing delegation results (24% CPU / `worker`, `HandleError(infra/unreachable)`) after real A-02 addressee & IP-disambiguation validation (real SSH preflight & local agent subgraph arrive in `A-04`).
- **Deferred Checks (with Triggers):**
  - `DC-A01-01` & `DC-A03-01`: Live L40 Ollama verification (A-01 row 10: `thinking.values`/`low` render parity; A-03 row 14: live I05 calibration matching local count vs `prompt_eval_count` at 57,344). **Trigger:** Group I `I-5` on L40 stand.
  - `DC-A03-02`: Live model quality evaluation of `A13` orchestrator prompt. **Trigger:** Group I `I-5` / Group E live model eval runs.
  - `DC-A02-02`: Real SSH preflight (`H-P2` `before_delegate`), per-invocation local agent subgraph, 4 escalations, and real handle execution (`HandleExecutor`). **Trigger:** Phases `A-04` and `A-05`.
  - `DC-A03-03`: Raise `LangGraphSessionRunner` default `recursion_limit` from 25 to `>= 250` (1000 confirmed with Senior U in `U-P4`) before 15-delegate / 40-read chains. **Trigger:** `U-P4` merge / `A-04` & `A-07` integration.

# Group A — Progress Journal

## Current Status
- **Active Phase:** `A-02` — **Completed & Ready for Merge into `main`** (awaiting Root Agent merge & go-ahead for `A-03`)
- **Code Branch:** `group-A-code` @ `0682512` (cleanly fast-forward on `main@dc498df`)
- **Docs Branch:** `group-A-docs` (journals committed for `A-02`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo at merge (`4f3fd0e`), `ruff` & `mypy` clean; real `I-1` & `H-P1` verified |
| `A-02` | A03–A05 | **Completed (awaiting merge)** | `0682512` | `dc498df` | 110/110 Group A (47 A-01 + 63 A-02), `ruff` & `mypy` clean across 23 files; closed `DC-A01-02b` on real `U-P1` `ServerRepository` + real `JournalStore`, `H-P1`, `I-1` |
| `A-03` | A06, A09, A13 | Next | — | — | LangGraph session (`StateGraph` + `U-P2` `LangGraphSessionRunner`), POST budget (100/400), `interrupt()`/Stop, orchestrator prompt |
| `A-04` | A07, A08, A14 | Planned | — | — | `delegate` SSH preflight (`H-P2`), per-invocation local agent subgraph, 4 escalations, local-agent prompt |
| `A-05` | A10, A11, A15, A16 | Planned | — | — | Inspector & curator cycles, card approval handoff, inspector & curator prompts |
| `A-06` | A12 | Planned | — | — | Protected install boundary, single-start consent, commit verification |
| `A-07` | A17, A18 | Planned | — | — | End-to-end acceptance of work & add graphs |

## Verified vs Deferred Checks (Cumulative through Phase A-02)
- **Verified (Real Components):**
  - **A-01 (47 tests):** All A-01 invariants & check rows 1–9, real `InMemorySaver`, real `I-1` `prepare_request`, real `H-P1` `available` + `Observation.wire()` + `HandleError.wire()`.
  - **A-02 (63 new tests; total 110/110 in `pytests/agents/`, `ruff` & `mypy` clean across 23 files):**
    - All 14 rows of `docs/plans/A/A-02.md` check table + full 10-case `(fmt_json, fmt_schema, format_valid, executed)` matrix (including `status=1e2`, `502.0`, `true`, `"502"`, `200`, `502`, `null`).
    - All 5 verbatim canon diagnostic examples verified directly against fenced blocks in `docs/canon/design/validation-feedback.md` and `docs/canon/design/context-assembly.md`.
    - Real `I-1` (`decode_ollama_reply`, `Reply`/`Failure`/`NotSent`, `prepare_request`, local IDs), real `H-P1` (`available`, `validate_handle_arguments`, `Observation`, `HandleError`), and real `U-P1` (`ServerRepository`, raw `ServerRow` with `deferred_raiseload=True` closing **`DC-A01-02b`**, and SQLite `JournalStore` including `tool.started`, `tool.rejected`, `tool.finished`, `system.error`, `ModelDispatchValidationRow`, `extract_replay_tool_record`, `redact_secrets`).
  - **Full Repo Suite (`coder-A` @ `dc498df`):** 349 Python-only tests across all 5 groups pass (110 A + 78 H + 101 I + 36 U Python + 24 E); 1 frontend Node/TS test (`pytests/app/test_openapi_ts.py`) fails in `coder-A` solely because `frontend/node_modules` is absent in `coder-A` worktree.
- **Test Doubles Used in A-02:**
  - Synthetic Ollama HTTP envelopes fed through real `decode_ollama_reply` (no live Ollama).
  - Test handler/delegate callbacks invoking real `validate_handle_arguments` + `Observation`/`HandleError` (no real SSH or LangGraph session execution yet).
- **Deferred Checks (with Triggers):**
  - `DC-A01-01`: A-01 Check row 10 — live Ollama render check on L40 stand (`thinking.values`, `think="low"`). **Trigger:** Group I `I-5`.
  - `DC-A02-01`: Wire A-02 dispatcher into LangGraph `StateGraph` (`run_turn`, 100/400 POST budget, `interrupt()`/Stop). **Trigger:** Phase `A-03`.
  - `DC-A02-02`: Wire real SSH preflight (`H-P2` `HostReader.before_delegate`) & real handle executors (`HandleExecutor`) into `delegate`/A05 executor. **Trigger:** Phases `A-04` and `A-05`.

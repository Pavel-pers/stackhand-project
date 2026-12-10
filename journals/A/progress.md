# Group A — Progress Journal

## Current Status
- **Active Phase:** `A-01` — **Completed & Ready for Merge into `main`** (awaiting Root Agent merge & go-ahead for `A-02`)
- **Code Branch:** `group-A-code` @ `5fdf256` (cleanly merged with `main@eb2e0c4`)
- **Docs Branch:** `group-A-docs` (journals committed for `A-01`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | Completed (awaiting merge) | `5fdf256` | `eb2e0c4` | 47/47 Group A tests, 132/132 full repo (A+H+I), `ruff` & `mypy` clean; integrated directly with merged `I-1` (`stackhand.inference`) and `H-P1` (`stackhand.handles`) |
| `A-02` | A03–A05 | Next | — | — | Dispatcher, strict Pydantic validation, diagnostic formatter, quotas & retry streaks |
| `A-03` | A06, A09, A13 | Planned | — | — | LangGraph session, `interrupt()`/`Command(resume=...)`, POST budget, orchestrator prompt |
| `A-04` | A07, A08, A14 | Planned | — | — | `delegate` SSH preflight, per-invocation local agent subgraph, 4 escalations, local-agent prompt |
| `A-05` | A10, A11, A15, A16 | Planned | — | — | Inspector & curator cycles, card approval handoff, inspector & curator prompts |
| `A-06` | A12 | Planned | — | — | Protected install boundary, single-start consent, commit verification |
| `A-07` | A17, A18 | Planned | — | — | End-to-end acceptance of work & add graphs |

## Verified vs Deferred Checks (Phase A-01)
- **Verified (Real Components):**
  - All A-01 invariants & check table rows 1–9 (`pytests/agents/`: 47/47 passed; full repo `pytests/`: 132/132 passed; `ruff check`: clean; `mypy`: 0 issues across 15 files).
  - Real `langgraph.checkpoint.memory.InMemorySaver` state round-trip compatibility.
  - Real `stackhand.inference` (`I-1`, `ModelInput`, `ModelConfig`, `prepare_request`, `LOCAL_TOOL_CALL_IDS_KEY`) end-to-end serialization across all 4 roles, D1/D2/d3, dual `host.now_resources` (local vs engine ID), and `remark`.
  - Real `stackhand.handles` (`H-P1`, `available(role, tags)`, `Observation.wire()`, `HandleError.wire()`) direct integration verifying 15/19/20/24 working handles, 12 `insp.*`, +0 for `unsupported:*`, `additionalProperties: false` on root & `$defs.Window`, zero SSH key leakage, and byte-identical determinism at `read == 0`.
- **Test Doubles Used (Local Fixtures in `pytests/agents/fixtures_h01.py`):**
  - Synthetic server/form records (including `RaiseloadServerRecord` for SQLAlchemy deferred-column safety) until `U-P1` merges.
  - Synthetic static instructions, checklist text, handle outputs, and D1/D2 diagnostic texts (role prompt templates arrive in `A-03..A-05`; diagnostic formatter in `A-02`).
  - Isolated 36-handle unit fixture catalog in `fixtures_h01.py` (complemented by live `stackhand.handles` integration suite in `test_handles_integration_a02.py`).
- **Deferred Checks (with Triggers):**
  - `DC-A01-01`: A-01 Check row 10 — live Ollama render verification on L40 stand (`thinking.values` in `/api/show`, `think="low"`, `ModelInput` ↔ HTTP JSON ↔ Ollama render after rejection and user `reply`). **Trigger:** completion of `I-5` on L40 stand (does not block `A-02`).
  - `DC-A01-02b`: Repeat A02 allowlist projection tests against real SQLAlchemy `stackhand.app` U01 models/projections. **Trigger:** merge of `U-P1` into `main` (close during `A-02` or immediately upon `U-P1` merge).

# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Phase:** `I-3` (`docs/plans/I/I-3-turn.md`, I05/I07/I08 `run_turn`) — **READY FOR MERGE TO `main`** (awaiting Root Agent merge & Phase I-4 go-ahead)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `dc498df`
- **Active coder:** None (Phase I-3 coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `ea946b1` (`ea946b1af8b43bc01588e9b33acadbd7e3876220`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1 | I01–I03 | Merged (`f3bba7c` / `2493df8`) | `82a1e6f` | `0391718` | All 7 invariants & 9 acceptance rows via `httpx.MockTransport` (`45 passed`, `ruff`/`mypy` clean). Live integrated with `A-01`. | Live Ollama `0.40.21` `think="low"` & thinking retention after clarification → Phase I-5. SDK 4-loss re-check → any SDK bump. |
| I-2 | I04–I05 (local) | Merged (`cb26c1e` / `867f027`) | `4394072` | `0dbeda7` | Both Modelfiles, `SHA256SUMS`, Ollama `v0.40.21` `qwen3.8` & `qwen3.5` renderers, SHA-256-verified GGUF tokenizer with 100% token-ID parity, exact `57344`/`57345` gates, H02 counter + `Observation.bounded` compatibility (`231 passed` repo). | Live L40 `ollama create`, `runtime_tag_digest`, `/api/show`, `_debug_render_only` & `prompt_eval_count` calibration → Phase I-5. |
| I-3 | I05, I07–I08 | Ready for merge | `ea946b1` | current | `TurnRunner`/`run_turn`, atomic two-phase A06 `AttemptAdmission`/`SessionCallBudget` (100/400), single `network`-only byte-identical retry, post-slot 120s deadline + monotonic clock, pre-slot/pre-POST/in-flight Stop cancellation, `RunBuildIdentity` + `hash_prompt_instruction`, `JournalStoreTurnObserver` verified live against SQLite `JournalStore` + `ev` view + `SLI_SQL_QUERY` (`307 passed` full repo, `121` in `pytests/inference/`, `ruff`/`mypy` clean). | Full graph session-closing integration (`model_limit`, `stopped`, `internal_error`) with Group A A03/A06 → Phase I-4. Live L40 stand checks → Phase I-5. |
| I-4 | I06 + interfaces | Next | — | — | — | Needs I-3 merged; `U-P1`/`U-P2`, `H-P1`/`H-P2`, `A-01` already on `main`; check `A-02`/`A-03` & `E-F02` availability on `main` |
| I-5 | I04–I05, I09–I10 | Planned | — | — | — | L40 Ollama `0.40.21`, both tags (`stackhand-qwen38-27b:q8`, `stackhand-qwen36-35b-a3b:q8`), Phoenix & tunnel ready; awaits I-3..I-4 |
| I-6 | I11–I12 | Planned | — | — | — | Needs I-5 + E15–E17 comparable baseline runs & ADR 008 |

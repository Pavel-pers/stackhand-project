# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Phase:** `I-4` (`docs/plans/I/I-4-scripted.md`, `I06` scripted model + cross-group interface checks) — **READY FOR MERGE TO `main`** (all CP1 phases `I-1..I-4` complete! Awaiting Root merge & Phase I-5 go-ahead)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `e710eb4`
- **Active coder:** None (Phase I-4 coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `faaad11` (`faaad11f89d6475497ed8e18402c6e70a59e2730`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1 | I01–I03 | Merged (`2493df8`) | `82a1e6f` | `0391718` | All 7 invariants & 9 acceptance rows via `httpx.MockTransport` (`45 passed`). Live integrated with `A-01`. | Live Ollama `0.40.21` `think="low"` & thinking retention after clarification → Phase I-5. SDK 4-loss re-check → any SDK bump. |
| I-2 | I04–I05 (local) | Merged (`867f027`) | `4394072` | `0dbeda7` | Both Modelfiles, `SHA256SUMS`, Ollama `v0.40.21` `qwen3.8`/`qwen3.5` renderers, SHA-256-verified GGUF tokenizer (100% parity vs stdlib reference), exact `57344`/`57345` gates, H02 counter + `Observation.bounded` (`231 passed`). | Live L40 `ollama create`, `runtime_tag_digest`, `/api/show`, `_debug_render_only` & `prompt_eval_count` calibration → Phase I-5. |
| I-3 | I05, I07–I08 | Merged (`e710eb4`) | `ea946b1` | `da8c7f9` | `TurnRunner`/`run_turn`, atomic two-phase A06 admission (100/400), single `network`-only byte-identical retry, post-slot 120s deadline, pre-slot/pre-POST/in-flight Stop, `RunBuildIdentity`, `JournalStoreTurnObserver` verified live against SQLite `JournalStore` + `ev` + `SLI_SQL_QUERY` (`307 passed`). | Full A06 graph loop closure → `A-03` merge; live L40 checks → Phase I-5. |
| I-4 | I06 + interfaces | Ready for merge | `faaad11` | current | `ScriptedAttemptClient` (finite FIFO, immutable deep-copied snapshots, violation retention even when caught, leftover failure, `is_fixture=True` + real-gen metric scrubbing, pre-start missing-fixture `incomplete`), runnable `python -m stackhand.inference.scripted_examples` (7 patterns), ALL 6 invariants & ALL 12 acceptance rows verified against live `A-01`/`A-02` (`dispatch_turn`, `JournalStoreDispatchSink`), live `H-P1`/`H-P2` (`Observation.bounded`, `available`), live `U-P1`/`U-P2` (`JournalStore`, real TCP uvicorn FastAPI REST/SSE + `Last-Event-ID` thinking isolation), and live `E-F02` (`load_test_package`) (`402 passed` full repo, `140` in `pytests/inference/`, `ruff`/`mypy` clean). | Full compiled A06 LangGraph loop closure → re-check once `A-03` merges; full E05 CLI runner check → re-check once `E-F03` merges (or in `I-6`); live L40 checks → Phase I-5. |
| I-5 | I04–I05, I09–I10 | Next (CP2) | — | — | — | Both L40 tags (`stackhand-qwen38-27b:q8` & `stackhand-qwen36-35b-a3b:q8`) already built on Ollama `v0.40.21` (`127.0.0.1:11434`); awaits I-4 merge & Root go-ahead! |
| I-6 | I11–I12 | Planned (CP4) | — | — | — | Needs I-5 + U13 + E15–E17 comparable baseline runs & ADR 008 |

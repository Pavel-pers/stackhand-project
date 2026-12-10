# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Phase:** `I-2` (`docs/plans/I/I-2-context.md`, I04–I05 local CPU part) — **READY FOR MERGE TO `main`** (awaiting Root Agent merge & Phase I-3 go-ahead)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `fab4475`
- **Active coder:** None (Phase I-2 coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `4394072` (`4394072c7b56db1ca901ce84ca0495fc0a12a9af`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1 | I01–I03 | Merged (`f3bba7c` / `2493df8`) | `82a1e6f` | `0391718` | All 7 invariants & 9 acceptance rows via `httpx.MockTransport` (`45 passed`, `ruff`/`mypy` clean). Live integrated with `A-01` (`4f3fd0e`). | Live Ollama `0.40.21` `think="low"` & thinking retention after clarification → Phase I-5. SDK 4-loss re-check → any SDK bump. |
| I-2 | I04–I05 (local) | Ready for merge | `4394072` | current | Both Modelfiles, `SHA256SUMS`, exact Ollama `v0.40.21` `qwen3.8` & `qwen3.5` renderers (26 Go-reference tests), SHA-256-verified GGUF tokenizer with 100% token-ID parity vs pure-Python stdlib GGUF BPE reference, exact `57344`/`57345` gates for both candidates, step-tagged exceptions, H02 raw-text counter + live `Observation.bounded` compatibility, zero-network enforcement (`231 passed` full repo, `101` in `pytests/inference/`, `ruff`/`mypy`/`shasum` clean). | Live L40 `ollama create`, `runtime_tag_digest`, `/api/show` `thinking.values`, `_debug_render_only` & `prompt_eval_count` calibration on `short` / `57344` / `57345` → Phase I-5 (`I-5-stand.md`). |
| I-3 | I05, I07–I08 | Next | — | — | — | Needs I-2 merged; `U-P1` `JournalStore` already on `main`; A06 admission double + real A06 alignment |
| I-4 | I06 + interfaces | Planned | — | — | — | Needs I-3; consumer checks with A, H, U, E as merged |
| I-5 | I04–I05, I09–I10 | Planned | — | — | — | L40 Ollama `0.40.21`, both pinned GGUFs, Phoenix & tunnel ready; awaits I-2..I-4 |
| I-6 | I11–I12 | Planned | — | — | — | Needs I-5 + E15–E17 comparable baseline runs & ADR 008 |

# Group I (Inference & Ollama Baseline) — Progress Log

## Current Status
- **Active Phase:** `I-1` (`docs/plans/I/I-1-native.md`, I01–I03) — **READY FOR MERGE TO `main`** (awaiting Root Agent merge & Phase I-2 go-ahead)
- **Base `main` revision merged into `group-I-code` & `group-I-docs`:** `add4000`
- **Active coder:** None (Phase I-1 coder retired via `manage_subagents(Action="kill")` after full verification)
- **Code branch (`group-I-code`) commit:** `82a1e6f` (`82a1e6ffe5875db95f77afca891f5c525a1f14eb`)
- **Docs branch (`group-I-docs`) commit:** pending commit of this update

## Phase History
| Phase | Tasks | Status | Code Commit | Docs Commit | Verified | Deferred / Trigger |
|---|---|---|---|---|---|---|
| I-1 | I01–I03 | Ready for merge | `82a1e6f` | current | All 7 invariants & all 9 acceptance rows of `I-1-native.md` via `httpx.MockTransport` (`45 passed`, `ruff` clean, `mypy` clean, 0 skips) | Live Ollama `0.40.21` `think="low"` & thinking retention after user clarification → Phase I-5 (`I-5-stand.md`). Pinned SDK loss re-check → any SDK version bump. |
| I-2 | I04–I05 | Next | — | — | — | Needs I-1 merged + GGUF tokenizer metadata (headers from verified `/mnt/storage/gguf/*.gguf` on L40) + Ollama `0.40.21` renderer logic |
| I-3 | I05, I07–I08 | Planned | — | — | — | Needs I-1, I-2; A06 admission & U02 event interfaces |
| I-4 | I06 + interfaces | Planned | — | — | — | Needs I-3; consumer checks with A, H, U, E as merged |
| I-5 | I04–I05, I09–I10 | Planned | — | — | — | L40 Ollama `0.40.21`, both pinned GGUFs, Phoenix & tunnel already up (`add4000`); awaits I-2..I-4 |
| I-6 | I11–I12 | Planned | — | — | — | Needs I-5 + E15–E17 comparable baseline runs & ADR 008 |

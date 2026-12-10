# Group E — Plan Notes, Dependencies & Deferred Promises

## Upcoming Phases & Cross-Group Dependencies
- **E-F02 (COMPLETE — `01d6762`, awaiting Root merge into `main`):**
  - All `F02-T01..T13` + E01 regressions verified green (300/300 repo tests passing after merging `main@dc498df`, `ruff check` clean).
  - Exported `stackhand.eval.package` (`load_test_package`, `compute_test_hash`, `resolve_chain`, `validate_package_contracts`, `compute_denominators`, `trace_v041_to_v05`) and rebuilt executable `tests/` v0.5 corpus (203 active leaves / 290 variants, `tests/migration.json`, `tests/inventory.jsonl` with contract `test_hash`).
  - Notify peer Seniors A, H, U upon merge so they can use executable v0.5 packages directly if helpful for integration testing.
- **Canon Update `canon-E-codex-judge` (COMPLETE — merged on `main@3a059d0`):**
  - Root Decision `RD-001` reflected across all 10 Group E docs (`judge.md`, `scoring.md`, `eval-results.md`, `runner.md`, `evaluation/README.md`, `evaluation/eval-catalog.md`, `E-F03/05/06/07.md`), audited & `APPROVED` by independent `canon-reviewer`, merged by Root at `main@3a059d0`.
- **E-F03 (Next after E-F02 — E05, E06, E12):**
  - Dependencies: E-F02 executable packages, merged `canon-E-codex-judge` (done at `3a059d0`), A production nodes, I client + scripted model (`I06`, coming in `I-4`), H wrapper (`H02`), U journal (`U02`).
  - **Already merged in `main@3a059d0` (from Senior I `I-2`):** `stackhand.inference` exports `BuildProfile`, `QWEN38_27B_PROFILE`, `QWEN36_35B_A3B_PROFILE`, `BUILD_PROFILES`, `get_build_profile`, `profile.manifest_identity()` (`expected_gguf_sha256`, `modelfile_sha256`, `metadata_gz_sha256`, `ollama_version="0.40.21"`, `renderer`, `parser`, baseline sampling/window, `runtime_tag_digest` via `with_runtime_tag_digest`). Tracked Modelfiles/checksums live in `models/inference/`.
- **E-F04 (E08, E09, E10):**
  - Dependencies: 6 stand VPSes (`infra/topology.json`), H07 Telegraf profiles, H13/H14 install/remove, U05 SQLite journal copy.
  - **Trigger before E-F04 (P-E04 — RD-002 Canon Alignment):** Review `docs/canon/design/sandbox.md` and, if needed, open a canon branch aligning snapshot/restoration language with RD-002 (coordinating with Senior H if H05/H07 sections are touched).

## Active Promises / Watchpoints
- [x] **P-E01 (Closed 2026-12-10 in `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned by Root; live `F01-T06` & `F01-T07` verified green (`runs/e07-clean-probe/*`).
- [x] **P-E02 (Closed 2026-12-10 upon `E-F01` merge):** Sent full `clean-probe` handoff details (`runs/e07-clean-probe/`, canonical key paths, `stackhand.eval.probe_host` API/CLI) to Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`) unblocking `H-P3` (`H05`) & `H07`.
- [x] **P-E03 (Closed 2026-12-10 at `main@3a059d0`):** Canon update branch `canon-E-codex-judge` (`204eaa3`) independently reviewed (`APPROVED`) and merged into `main`.
- [ ] **P-E04 (Trigger: before E-F04 start):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via canon review.

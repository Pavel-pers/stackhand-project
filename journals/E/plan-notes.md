# Group E — Plan Notes, Dependencies & Deferred Promises

## Upcoming Phases & Cross-Group Dependencies
- **E-F02 (Merged `main@e710eb4`):**
  - All `F02-T01..T13` + E01 regressions verified green; notified Seniors A, H, U of `stackhand.eval.package` & v0.5 executable `tests/` on `main`.
- **Canon Update `canon-E-codex-judge` (Merged `main@3a059d0`):**
  - Root Decision `RD-001` reflected across all 10 Group E docs, audited & `APPROVED` by independent `canon-reviewer`.
- **E-F03 (COMPLETE — `155550f`, awaiting Root merge into `main`):**
  - All `F03-T01..T12` verified green (432/432 repo tests passing after merging `main@de44c12`, `ruff check` clean).
  - Live `codex exec` (`codex-cli 0.172.0`, `gpt-6.2-astra`, `low`) verified on BOTH halves of `judge-orch-report` control pair (`runs/e-f03-judge-control-pair/control-pair-report.json`); live Ollama `stackhand-qwen38-27b:q8` + Codex judge verified on `F03-T03` `node-isolate` (`runs/e-f03-live-node-isolate/`).
  - Exported `stackhand.eval.{judge,scoring,runner,cli}` (`stackhand-eval {run,score,judge-control-pair,verify-dataset}`).
- **E-F04 (E08, E09, E10):**
  - Dependencies: 6 stand VPSes (`infra/topology.json`), H07 Telegraf profiles, H13/H14 install/remove, U05 SQLite journal copy (`U-P3` `export_observations_bundle` already merged on `main@9f17496`!).
  - **Trigger before E-F04 (P-E04 — RD-002 Canon Alignment):** Review `docs/canon/design/sandbox.md` and, if needed, open a canon branch aligning snapshot/restoration language with RD-002 (coordinating with Senior H if H05/H07 sections are touched).
- **E-F05 (E16, E14) — Upstream `U-P3` Exports Already Merged on `main@9f17496`:**
  - `stackhand.app.replay`: `BuildIdentity`, `ManifestIdentity`, `compare_manifest_identities`, `ScopeCompleteness`, `ObservationsBundle`, `export_observations_bundle`, `save_observations_bundle`, `load_observations_bundle`, `extract_replay_from_bundle`, `ReplayedHandleExecutor`, `diagnose_turn_divergence`.
  - `stackhand.app.metrics`: `compute_sli_report`, `compute_latency_stats`, `compute_resource_stats` (RD-003 `$0.50/h` default, measured-only GPU).
  - `stackhand.app.telemetry` & `config`: `build_stand_config`, `TelemetryRecorder`, `check_phoenix_otlp_smoke` (live L40 Phoenix verified!).

## Active Promises / Watchpoints
- [x] **P-E01 (Closed 2026-12-10 in `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned by Root; live `F01-T06` & `F01-T07` verified green (`runs/e07-clean-probe/*`).
- [x] **P-E02 (Closed 2026-12-10 upon `E-F01` merge):** Sent full `clean-probe` handoff details (`runs/e07-clean-probe/`, canonical key paths, `stackhand.eval.probe_host` API/CLI) to Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`) unblocking `H-P3` (`H05`) & `H07`.
- [x] **P-E03 (Closed 2026-12-10 at `main@3a059d0`):** Canon update branch `canon-E-codex-judge` (`204eaa3`) independently reviewed (`APPROVED`) and merged into `main`.
- [ ] **P-E04 (Trigger: before E-F04 start):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via canon review.

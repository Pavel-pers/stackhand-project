# Group E — Plan Notes, Dependencies & Deferred Promises

## Upcoming Phases & Cross-Group Dependencies
- **E-F02 (Merged `main@e710eb4`):**
  - All `F02-T01..T13` + E01 regressions verified green; notified Seniors A, H, U of `stackhand.eval.package` & v0.5 executable `tests/` on `main`.
- **Canon Update `canon-E-codex-judge` (Merged `main@3a059d0`):**
  - Root Decision `RD-001` reflected across all 10 Group E docs, audited & `APPROVED` by independent `canon-reviewer`.
- **E-F03 (Merged `main@f9ce38c`):**
  - All `F03-T01..T12` verified green (432/432 repo tests passing), live `codex exec` control pair & live Ollama `F03-T03` verified.
- **E-F04 (COMPLETE — `d63ed44`, awaiting Root merge into `main`):**
  - All 6 stand VPSes (`bastion-svc`, `web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`) + `wg-stand` overlay provisioned & live-verified (`runs/e08-stand/manifest.json`, 6 clean Stand `I` `baselines/*-before.json`, `verify-stand-hosts.json`, `srv-1c-seed-audit/`, `verification-report.json` `overall_ok: true`; `clean-probe` untouched).
  - All `F04-T01..T08` verified (`85/85` `pytests/eval/`, `556/556` non-SPA repo tests, `ruff check` clean).
  - **Deferred Watchpoint `P-E05` (Trigger: Group H `H-P4`/`H-P5`/`H-P6` merges):** Cross-validate `stackhand.eval.history_gen` against `H-P4` live 17-`src` samples; run live Stand `I -> M` Telegraf install + live `F04-T03` `host.auth_events` / `F04-T04` Chain #4 H13+`host.backup_files` / `F04-T05` live H13 rollback legs once `H-P4..H-P6` merge (closing in `E-F06`!).
- **E-F05 (E16, E14) — Upstream Exports Already Merged on `main@6ac1ce4`:**
  - **`U-P3` (`main@9f17496`):** `stackhand.app.replay` (`BuildIdentity`, `ManifestIdentity`, `compare_manifest_identities`, `ScopeCompleteness`, `ObservationsBundle`, `export_observations_bundle`, `save_observations_bundle`, `load_observations_bundle`, `extract_replay_from_bundle`, `ReplayedHandleExecutor`, `diagnose_turn_divergence`), `stackhand.app.metrics` (`compute_sli_report`, `compute_latency_stats`, `compute_resource_stats`), `stackhand.app.telemetry` & `config` (`build_stand_config`, `TelemetryRecorder`, `check_phoenix_otlp_smoke`).
  - **`A-03` (`main@c4a45cb`) & `A-04` (`main@6ac1ce4`):** `stackhand.agents` (`build_work_graph`, `runtime.py`, `load_orchestrator_prompt`, per-invocation local agent subgraph, 4 escalations, `local_agent.md` prompt — full working-path graph!).
  - **`H-P3` (`main@6ac1ce4`) & `RD-005`:** Live `H05` completed on E07 `clean-probe` (12/12 cold Telegraf 1.40.4-1 installs 26.00–28.88 s, 12/12 clean rollbacks); official §11 timeouts fixed at **`120 s` install / `60 s` rollback & uninstall (`RD-005`)**.
  - **`I-5` (`main@a82e588`) & `RD-006`:** Live L40 Ollama `0.40.21` protocols saved in `models/inference/stand_reports/` (`stand_verification_report.json`, `qwen38-27b.json`, `qwen36-35b-a3b.json`). `stackhand-qwen38-27b:q8` (`digest=fc2c2411...`) is baseline compatible (`0`-token delta @ `57,344`, named `think="low"`, 5/5 thinking retention, 12/12 Phoenix); stock `stackhand-qwen36-35b-a3b:q8` (`RENDERER qwen3.5`) is empirically incompatible (`F07-T01` boolean `thinking.values`), with isolated `RENDERER qwen3.8` single-variable tag (`q8-r38`) authorized at CP4 under `RD-006`.

## Active Promises / Watchpoints
- [x] **P-E01 (Closed 2026-12-10 in `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned by Root; live `F01-T06` & `F01-T07` verified green (`runs/e07-clean-probe/*`).
- [x] **P-E02 (Closed 2026-12-10 upon `E-F01` merge):** Sent full `clean-probe` handoff details (`runs/e07-clean-probe/`, canonical key paths, `stackhand.eval.probe_host` API/CLI) to Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`) unblocking `H-P3` (`H05`) & `H07`.
- [x] **P-E03 (Closed 2026-12-10 at `main@3a059d0`):** Canon update branch `canon-E-codex-judge` (`204eaa3`) independently reviewed (`APPROVED`) and merged into `main`.
- [ ] **P-E04 (Trigger: before E-F04 start):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via canon review.

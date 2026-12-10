# Group E — Plan Notes, Dependencies & Deferred Promises

## Upcoming Phases & Cross-Group Dependencies
- **E-F02 (Merged `main@e710eb4`):**
  - All `F02-T01..T13` + E01 regressions verified green; notified Seniors A, H, U of `stackhand.eval.package` & v0.5 executable `tests/` on `main`.
- **Canon Update `canon-E-codex-judge` (Merged `main@3a059d0`):**
  - Root Decision `RD-001` reflected across all 10 Group E docs, audited & `APPROVED` by independent `canon-reviewer`.
- **E-F03 (Merged `main@f9ce38c`):**
  - All `F03-T01..T12` verified green (432/432 repo tests passing), live `codex exec` control pair & live Ollama `F03-T03` verified.
- **E-F04 (Merged `main@ad923dd`):**
  - All 6 stand VPSes (`bastion-svc`, `web-01`, `srv-1c`, `acc-01`, `gw-01`, `cafe-05`) + `wg-stand` overlay provisioned & live-verified (`runs/e08-stand/manifest.json`, 6 clean Stand `I` `baselines/*-before.json`, `verify-stand-hosts.json`, `srv-1c-seed-audit/`, `verification-report.json` `overall_ok: true`; `clean-probe` untouched).
  - **Deferred Watchpoint `P-E05` (Trigger: Group H `H-P5`/`H-P6` merges — `H-P4` landed at `main@a385461`!):**
    - `H-P4` (`main@a385461`) already verified `stackhand.eval.history_gen.generate_synthetic_history` through `parse_observation_stream` with 0 errors and added live `Telegraf 1.40.4-1` samples in `pytests/handles/fixtures/h07_live_samples.json` (noting empirical archive naming `<src>.<YYYY-MM-DD>-<unix>.jsonl` via `stackhand.handles.is_archive_filename_for_src` and `tags.kind="snapshot"` for `jobs`/`backup_files`, both supported seamlessly by `H-P5`!).
    - Remaining in `P-E05` (close in `E-F06` once `H-P5`/`H-P6` land): run live Stand `I -> M` Telegraf install + live `F04-T03` `host.auth_events` / `F04-T04` Chain #4 H13+`host.backup_files` / `F04-T05` live H13 rollback legs, and cross-check `history_gen.py` against `h07_live_samples.json`.
- **E-F05 (COMPLETE — `70ad65f`, awaiting Root merge into `main`):**
  - All `F05-T01..T11` verified green (**724/724 full repo tests passing**, `99/99` `pytests/eval/`, `ruff check` clean).
  - Live `main/e2e/info/05-disk-usage-1c` verified end-to-end on live `srv-1c` + live L40 Ollama (`fmt=5/5`) + live L40 Phoenix (`trace_id=07b3f5151f7b5cc477f9e86ffc03643f`, indexed!) + live Codex CLI judge + stand-free replay (`0` SSH after deleting SQLite!) + `system/chat-limit/02` C via `ScriptedAttemptClient` (`runs/e-f05-live-replay/`).
  - Exported `stackhand.eval.results`, `stackhand.eval.replay`, and CLI `stackhand-eval {recompute,compare,localize,replay}`.
- **E-F06 (Next — E11, E13, E15: System Suite, All 7 Chains & Baseline Admission):**
  - Upstream merged on `main@4d5ef7c`: `A-01..A-05` (`work_graph`, `add_graph`, all 4 prompts), `U-P1..U-P6` (`JournalStore`, `SessionManager`, `ServerDeletionService`, `replay`, `metrics`, `telemetry`, zero-restart outage recovery, all 12 §2.2 outcomes), `H-P1..H-P4` (36 handles catalog, SSH/insp/B handles, H05 probe, all 17 `src` Telegraf profiles), `I-1..I-6 Part 1` (`TurnRunner`, `ScriptedAttemptClient`, `baseline.py`, `stand_reports/`).
  - Check with Root whether `A-06`/`A-07` (`A12` install boundary) and `H-P5`/`H-P6` (`H08`/`H11`/`H13`/`H14` Type A readers + production installer/uninstaller) are merged or in flight before running live Stand `I -> M` Telegraf install (`P-E05`) and full live add+install chains in `E-F06`.

## Active Promises / Watchpoints
- [x] **P-E01 (Closed 2026-12-10 in `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned by Root; live `F01-T06` & `F01-T07` verified green (`runs/e07-clean-probe/*`).
- [x] **P-E02 (Closed 2026-12-10 upon `E-F01` merge):** Sent full `clean-probe` handoff details (`runs/e07-clean-probe/`, canonical key paths, `stackhand.eval.probe_host` API/CLI) to Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`) unblocking `H-P3` (`H05`) & `H07`.
- [x] **P-E03 (Closed 2026-12-10 at `main@3a059d0`):** Canon update branch `canon-E-codex-judge` (`204eaa3`) independently reviewed (`APPROVED`) and merged into `main`.
- [ ] **P-E04 (Trigger: before E-F04 start):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via canon review.

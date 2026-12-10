# Group E — Plan Notes, Dependencies & Deferred Promises

## Upcoming Phases & Cross-Group Dependencies
- **E-F02 (Active — E02, E03, E04):**
  - Base `main@fab4475` includes all three upstream contracts ready for direct schema/fixture validation:
    - **Group H (`H-P1`):** `stackhand.handles` (`CATALOG` 36 handles incl. `host.log_errors`, `host.ssh_access`, `web.cert_expiry`, `available`, `get_handle`, `Observation`, `HandleError`, `no_data`, `infra_error`, `invalid_param`, `validate_handle_arguments`, `INSPECTOR_CHECKLIST`, `evaluate_trajectory`).
    - **Group A (`A-01`):** `stackhand.agents` (`ROLE_SPECS`, `GRAPH_SPECS`, `HISTORY_BOUNDARIES`, `role_history_boundary`, `WorkGraphState`, `LocalAgentRunState`, `AddGraphState`, `assemble_model_input`).
    - **Group U (`U-P1`):** `stackhand.app.journal` (`JournalStore`, all 16 U02 event kinds, `extract_replay_tool_record`, `ReplayToolRecord`, `ev` view & `SLI_SQL_QUERY`) + `stackhand.app.servers`.
  - Root macOS hygiene request: ignore `.DS_Store` in `_hash_tree` (`pytests/eval/test_inventory.py`) and all tree/hash walkers.
- **Canon Update `canon-E-codex-judge` (Running in parallel with E-F02, before E-F03):**
  - Implements Root Decision `RD-001` in Group E's owned canon documents (`docs/canon/prompts/judge.md`, `docs/canon/design/scoring.md`, `docs/canon/contracts/eval-results.md`, plus checking `docs/canon/design/runner.md` / `docs/evaluation/README.md`).
  - Must pass independent `canon-reviewer` (`Model: "inherit"`) and Root approval before E-F03 begins.
- **E-F03 (E05, E06, E12):**
  - Dependencies: E-F02 executable packages, merged `canon-E-codex-judge`, A production nodes, I client + scripted model (`I06`), H wrapper (`H02`), U journal (`U02`).
- **E-F04 (E08, E09, E10):**
  - Dependencies: 6 stand VPSes (`infra/topology.json`), H07 Telegraf profiles, H13/H14 install/remove, U05 SQLite journal copy.
  - **Trigger before E-F04 (P-E04 — RD-002 Canon Alignment):** Review `docs/canon/design/sandbox.md` and, if needed, open a canon branch aligning snapshot/restoration language with RD-002 (coordinating with Senior H if H05/H07 sections are touched).

## Active Promises / Watchpoints
- [x] **P-E01 (Closed 2026-12-10 in `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned by Root; live `F01-T06` & `F01-T07` verified green (`runs/e07-clean-probe/*`).
- [x] **P-E02 (Closed 2026-12-10 upon `E-F01` merge):** Sent full `clean-probe` handoff details (`runs/e07-clean-probe/`, canonical key paths, `stackhand.eval.probe_host` API/CLI) to Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`) unblocking `H-P3` (`H05`) & `H07`.
- [ ] **P-E03 (Active — target: before E-F03 start):** Execute RD-001 canon update branch (`canon-E-codex-judge`) with `canon-reviewer` and Root approval.
- [ ] **P-E04 (Trigger: before E-F04 start):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment via canon review.

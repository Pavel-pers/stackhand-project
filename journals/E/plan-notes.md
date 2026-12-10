# Group E — Plan Notes, Dependencies & Deferred Promises

## Upcoming Phases & Cross-Group Dependencies
- **E-F01 (Complete — awaiting Root merge of `a7c759f` into `main`):**
  - All `F01-T01..T07` verified green (including live `F01-T06` & `F01-T07` on `clean-probe` `164.92.107.75`).
  - **Handoff out of E-F01 (Trigger P-E02):** Immediately after Root merges `E-F01` to `main`, notify Senior H (`b6daab61-b7b4-481f-97a2-e34dc9023f53`) with exact `runs/e07-clean-probe/` paths, canonical key paths under `/Users/ppers/self-projects/stackhand-project/infra/keys/`, and `stackhand.eval.probe_host` API/CLI for `H-P3` (`H05`) & `H07`.
- **E-F02 (Next — E02, E03, E04):**
  - Dependencies: E-F01 inventory (complete), A01 (`roles-context.md`, `tool-dispatch.md`), H01/H02 (`handles.md`, `toolkit-lifecycle.md`), U02 (`journal.md`, `session-api.md`).
  - **Already merged in `main@eb2e0c4` (from Senior H `H-P1`):** `stackhand.handles` exports `CATALOG` (all 36 handles incl. H12 `host.log_errors`, `host.ssh_access`, `web.cert_expiry`), `available(role, tags=())`, `get_handle(name)`, `Handle.arguments`, `Handle.tool_schema()`, `Observation`, `HandleError`, `no_data`, `infra_error`, `invalid_param`, `validate_handle_arguments`, `ValidationContext`, `INSPECTOR_CHECKLIST`, `expected_checks`, `checklist_for_inspection`, `unsupported_tags_for_components`, `evaluate_trajectory`. All 14 examples from `docs/sources/attachments/E/stackhand-E02-contract-examples.json` verified.
  - Check what A01/U02 contracts have landed on `main` before launching the fresh E-F02 coder (and align fixtures/schemas with both canon and merged `stackhand.agents` / `stackhand.handles` / `stackhand.app`).
- **E-F03 (E05, E06, E12):**
  - Dependencies: E-F02 packages, A production nodes, I client + scripted model (`I06`), H wrapper (`H02`), U journal (`U02`).
  - **Trigger before E-F03 (P-E03 — RD-001 Canon Update):** Create dedicated canon branch `canon-E-codex-judge` to update `docs/canon/prompts/judge.md`, `docs/canon/design/scoring.md`, and `docs/canon/contracts/eval-results.md` replacing Claude/LiteLLM with local `codex exec` CLI (`codex-cli 0.172.0`, model `gpt-6.2-astra`, `model_reasoning_effort="low"`, `--ephemeral --sandbox read-only --ignore-user-config --skip-git-repo-check`), run `canon-reviewer`, and submit to Root Agent for merge into `main`.
- **E-F04 (E08, E09, E10):**
  - Dependencies: 6 stand VPSes (`infra/topology.json`), H07 Telegraf profiles, H13/H14 install/remove, U05 SQLite journal copy.
  - **Trigger before E-F04 (P-E04 — RD-002 Canon Alignment):** Review `docs/canon/design/sandbox.md` and, if needed, update via canon branch to reflect RD-002 non-API deterministic reset + WireGuard/IP-alias stand topology on the 6 DigitalOcean VPSes (checking with Senior H if H05/H07 wording is touched).

## Active Promises / Watchpoints
- [x] **P-E01 (Closed 2026-12-10 in `E-F01`):** `clean-probe` (`164.92.107.75`) provisioned by Root; live `F01-T06` & `F01-T07` verified green (`runs/e07-clean-probe/*`, zero diff after deterministic restore, `cleanup-diff.json` audit preserved untouched).
- [ ] **P-E02 (Trigger: immediately upon Root merging E-F01 to `main`):** Notify Senior H with `clean-probe` handoff artifacts (`runs/e07-clean-probe/handoff.md`, `manifest.json`, `before.json`, `stackhand.eval.probe_host`) for `H-P3` (`H05`) and `H07`.
- [ ] **P-E03 (Trigger: before E-F03 start):** Execute RD-001 canon update branch (`canon-E-codex-judge`) with `canon-reviewer` and Root approval.
- [ ] **P-E04 (Trigger: before E-F04 start):** Check whether `docs/canon/design/sandbox.md` needs RD-002 alignment (non-API snapshot baseline & restoration) via canon review.

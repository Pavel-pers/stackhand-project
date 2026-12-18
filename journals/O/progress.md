# Group O (Observability & Failure Analysis) — Progress Log

## 2026-12-18 20:15 (Bootstrap)
- Base revision: `1fef295` (`main`) + Group O bootstrap (`RD-008`).
- Plans imported into `docs/plans/O/` (`README.md`, `REUSE.md`, `OSS.md`, `O-01.md`..`O-07.md`, `MR-1e.md`, `MR-1e.trace.json`, `REVIEW.md`).
- Phase order: `O-01 → O-02 → O-03 → (O-04 || O-05) → O-06 → O-07` (77 acceptance checks).
- Active status: **CP-O1 (`O-01..O-03`, ALL 35 OFFLINE CHECKS) COMPLETE (`group-O-code@bd49dfb` atop `main@0f7d4b2`) — ALL 5 cross-group findings resolved & verified (`104 passed, 1 live-stand gated skip`; `155 passed` across 5-group observability matrix)!**

## 2026-12-18 19:39 UTC — Checkpoint CP-O1 Cross-Group 35-Check Integration & Acceptance (`O-01-T01..O-03-T13`)
- **Code commit (`group-O-code`):** `bd49dfb` (`bd49dfbfa6179bc8653bbd93910b9cb73537b813`) — `test(O): close CP-O1 35-check cross-group acceptance suite (O-01..O-03) and Finding 3 TTFT allowlist` (atop `main@0f7d4b2` with `U-P13`, `A-14`, `H-P15`, `I-13`, `E-F14`).
- **Delivered:** `pytests/observability/test_cp_o1_acceptance.py` (35 offline checks + 1 `STACKHAND_LIVE_STAND=1` live Phoenix hook), `pytests/observability/_cp_o1_fixtures.py`, `stackhand/observability/contracts.py` (30-code closed `TTFT_MISSING_REASONS` allowlist, `OD-006`), `pytests/observability/test_o01_helpers.py` (+ allowlist test).
- **Verified checks:**
  - `ruff format --check` & `ruff check stackhand/observability pytests/observability`: `All checks passed!`
  - `mypy --follow-imports=silent stackhand/observability pytests/observability`: `Success: no issues found in 15 source files`
  - `pytest pytests/observability/ -v`: **`104 passed, 1 skipped in 10.51s`** (`35/35` offline CP-O1 + `32` O-01 helpers + `27` O-04 Part 1 + `10` O-07; 1 gated skip: `test_cp_o1_live_phoenix_tree_parity_when_stand_enabled` for 23:00 MSK live stand).
  - 5-group cross-observability matrix (`observability` + `app/test_o01_observability.py` + `agents/test_observability_o02_o03.py` + `handles/test_o03_telemetry.py` + `inference/test_o02_t09_live.py`): **`155 passed, 1 skipped`** (0 failures).
  - All 5 cross-group findings surfaced during CP-O1 (`O-03-T11` `closed_event_id`, `O-03-T13` `turn_id`/`event_id`, `O-02-T09` `ttft_missing_reason`, `O-01-T02` distinct `install_operation_id`, `O-03-T12` `ReplayToolRecord.wire_str`) verified RESOLVED end-to-end.
- **Deferred checks (with triggers):**
  - Live stand Phoenix tree parity (`STACKHAND_LIVE_STAND=1`, `test_cp_o1_live_phoenix_tree_parity_when_stand_enabled`) & live L40 4-role `O-02-T09` persisted Run 2 (`I-12b`) -> trigger: 23:00 MSK when replacement L40 + Phoenix tunnel `127.0.0.1:6006` come back online.

## 2026-12-18 18:33 UTC — Phase O-04 Part 1 (Strict Offline Replay Bundle & Isolation Guardrails) — MERGED (`main@d04446e`)
- **Code commit (`group-O-code`):** `f63fda8` (`f63fda8304f6e06c65906411d3da20952ac44ab0`, merging `f7fcb7f` with `main@6a185f3` `A-12` + `U-P11`, zero conflicts).
- **Delivered:** `stackhand/observability/replay_bundle.py` + `pytests/observability/test_o04_bundle.py`.
- **Verified checks:**
  - `ruff format --check` & `ruff check stackhand/observability pytests/observability`: `All checks passed!`
  - `mypy stackhand/observability pytests/observability`: `Success: no issues found in 13 source files`
  - `pytest pytests/observability/ pytests/app/test_replay.py pytests/eval/test_replay.py -v`: **`77 passed in 4.83s`** (`31` O-01 + `27` O-04 Part 1 + `10` O-07 + `4` app/replay + `5` eval/replay; 0 failures, 0 skips).
- **Deferred checks (with triggers):**
  - `O-04` Part 2 (full end-to-end LangGraph offline replay runner `O-04-T01..T05`, `T09..T11`) -> trigger: after Wave `A-13` (`04.2`/`04.5` LangGraph replay seams) merges to `main`.

## 2026-12-18 18:15 UTC — Phase O-07 Failure Analysis, Postmortem & Design §9.4–9.5 Generator — MERGED (`main@5d2cbe8`)
- **Code commit (`group-O-code`):** `45a0eff` (`45a0eff3e663b8356caa1b481f3f0c5792ac19f5`) — `feat(O): add O-07 failure analysis, incident postmortem & reproducible design generator`
- **Delivered:** `stackhand/observability/failures.py`, `stackhand/observability/templates/{_macros,failures_index,failure_case,incident_postmortem,design_section_9_4_9_5}.md.j2`, and `pytests/observability/test_o07_failures.py`.
- **Verified checks:**
  - `ruff check stackhand/observability pytests/observability`: `All checks passed!`
  - `mypy stackhand/observability pytests/observability`: `Success: no issues found in 11 source files`
  - `pytest pytests/observability/ -v`: **`41 passed in 2.09s`** (`31` O-01 + `10` O-07 covering ALL `O-07-T01..T09` incl. real `MR-1e` bundle verification + client import firewall)
  - `pytest pytests/observability/ pytests/eval/test_results.py pytests/app/test_replay.py -v`: **`53 passed in 2.32s`**
  - Full `pytest pytests/ -q`: **`1228 passed, 6 skipped`** (+ 4 known worktree-local missing `frontend/dist` tests; 0 Python regressions).
- **Deferred checks (with triggers):**
  - Generating live `runs/<o06-id>/failures/{index.md,<case_id>.md}`, incident postmortems, R1 manual verification ledger (`0/N`), and `docs/design_doc.md` §9.4–9.5 tables -> trigger: immediately upon completion of live 489-run 27B `O-06` eval run.

## 2026-12-18 17:48 UTC — Phase O-01 Shared Helpers (`stackhand/observability/`) — MERGED (`main@8dfd00b`)
- **Code commit (`group-O-code`):** `f0c556a` (`f0c556ae2542f4b80755077636be64dc615af6f1`) — `feat(O): add stackhand.observability shared pure helpers and O-01 unit tests`
- **Delivered:** `stackhand/observability/{__init__,contracts,safe_log,openinference,pointer,phoenix,ttft}.py` + `pytests/observability/test_o01_helpers.py`.
- **Verified checks:**
  - `ruff check stackhand/observability pytests/observability`: `All checks passed!`
  - `mypy stackhand/observability pytests/observability`: `Success: no issues found in 9 source files`
  - `pytest pytests/observability/test_o01_helpers.py -v`: `31 passed in 0.96s` (clean subprocess client-import firewall, Pydantic `01b` strict safe log filter & Uvicorn adapter, OpenInference `02b`/`03a` token & tool I/O rules, RFC 6901 `03d` pointer resolver, `01c` 101-span Phoenix client + HTTPX + OTLP parity + live proxy/header/redirect leak firewall, `02.6`/`02e` fail-closed TTFT header parser).
  - Full `pytests/`: `1167 passed, 5 skipped` (+ 4 pre-existing worktree-local missing untracked `frontend/dist` & `frontend/node_modules` tests; 0 Python regressions).
- **Deferred checks (with triggers):**
  - End-to-end `O-01-T01..T09`, `O-02-T01..T13`, `O-03-T01..T13` cross-group integration & live Phoenix / live L40 TTFT checks -> trigger: immediately after `U`, `A`, `H`, `I`, `E` merge their `OD-002` waves to `main` (CP-O1).

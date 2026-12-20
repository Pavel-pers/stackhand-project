# Group O (Observability & Failure Analysis) — Progress Log

## 2026-12-18 20:15 (Bootstrap)
- Base revision: `1fef295` (`main`) + Group O bootstrap (`RD-008`).
- Plans imported into `docs/plans/O/` (`README.md`, `REUSE.md`, `OSS.md`, `O-01.md`..`O-07.md`, `MR-1e.md`, `MR-1e.trace.json`, `REVIEW.md`).
- Phase order: `O-01 → O-02 → O-03 → (O-04 || O-05) → O-06 → O-07` (77 acceptance checks).
- Active status: **GROUP O (`O-01..O-07`, 77/77 checks) + CLOSED HOLDOUT (`24/24`) + `O-07-Disclosure` (`RD-009`) + `O-07-Traces-Memory` (`group-O-code@5db3748`) COMPLETE!** All 12 `O-04` incident bundles + extracted `INC-O06-001` SQLite trace and reproducible `memory-metrics-report.{json,md}` are committed and verified (`171 passed, 1 skipped`) ready for `design-agent`.

## 2026-12-20 14:14 UTC — Wave `O-07-Traces-Memory` (Incident Traces in Repo & Memory Metrics Report for `design-agent`, `OD-014`)
- **Code/Artifacts commit (`group-O-code`):** `5db3748` (`5db374813fa02d84db3c4797e5bb94c5d269cff4`) atop `main@4db0dd0` (`115` files changed: `4` modified, `111` added; `0` touches to `docs/design_doc.md`, `tests/`, `stackhand/observability/*`, `models/inference/stand_reports/*`).
- **Delivered (`group-O-code`):**
  - Attached all **12** bit-for-bit unmodified `O-04` strict v2 replay bundles referenced by `INC-O06-001..003` & §9.5 (`12/12` `load_and_verify_replay_bundle` `strict_v2, full_replay_verified=True`, exact `bundle_anchors.json` SHA-256 match) via targeted `.gitignore` exceptions (keeping ~476 sibling bundles & holdout bundles ignored).
  - Extracted full `chain/03` R1 SQLite trace (`sess-7f1bf2ef08f84f50b88b7869dae78cb3`, `seq=1..725`, `59/59` calls with unmodified prompts/thinking/outputs/validations + `chain/04` R1 `189.138s` overlap control) into `runs/o06-qwen38-27b/incident_traces/INC-O06-001-chain03-r1-sqlite-trace.json`.
  - Added `## Attached Trace Artifacts (In Repo)` with relative Markdown links to `INC-O06-001..003.md`.
  - Generated reproducible `runs/o06-qwen38-27b/memory-metrics-report.{json,md}` (all 4 roles across open `2,156`, isolated `chain/03` R1 `59`, and holdout `219`; `0` live context overflows + `2/2` system tests + `I10` `57,344/57,345`; `ServerDescription` GGUF token sizes & §6.6 `stale-backup`/`wrong-role`/`system/delete/*`; `212.39 MiB` SQLite episodic journal across `158` sessions / `22,295` events; `8` explicit `MEM-GAP-01..08` unmeasured pilot items).
- **Verified checks:** `0` leaks across all `115` files, `53/53` relative Markdown links valid, `verify_rendered_o07_bundle ok=True` (`333/333`, `912/912`, `0` errors), `12/12` `O-04` strict v2 verified, `pytest -W ignore pytests/observability/ pytests/inference/test_o06_reconciliation.py` -> **`171 passed, 1 skipped in 13.92s`**.

## 2026-12-20 12:22 UTC — Wave `O-07-Disclosure` (`RD-009`: Holdout Failure Breakdown & Baseline Comparison in Design §9.4–9.5 & Canon, `OD-013`)
- **Base revision:** `main@0611d7e` (zero code/eval/report edits; untouched `stackhand/observability/*`, `tests/`, `models/inference/stand_reports/o06_27b_holdout_reconciliation.{json,md}`, `runs/o06-qwen38-27b/{design_9_4_9_5.md,failures/*}`).
- **Delivered (`group-O-docs`):**
  - Added **`RD-009`** in `docs/canon/decisions.md` recording owner authorization (20.12.2026) for publishing `runs/o06-holdout-qwen38-27b/failure-reasons-summary.md`, `runs/o06-holdout-qwen38-27b/judge-spot-check-r1.{md,json}`, and `runs/baseline-qwen38-27b-r1-judged-by-main/{comparison-vs-main-o06-r1.md,manifest.json,summary.json,judge-spot-check-r1.{md,json}}`, declaring `holdout-e2e-v1` disclosed (future blind checks require `holdout-e2e-v2`) while keeping the automated `O-07 07.6` code firewall (`PublicHoldoutOutcomeRow`, `verify_rendered_o07_bundle`, `public-holdout-outcomes.json`) and Group I's `o06_27b_holdout_reconciliation.{json,md}` (`529/529`) unchanged.
  - Updated `docs/design_doc.md` (§9.4–9.5) and `docs/canon/traceability.md` with: git-published holdout R1 ledger status (`0/7`), compact `holdout-e2e-v1` failure breakdown (`6/24` `skipped_broken_e2e`, `3/24` missing handles, 6-criterion table across `18` judged runs), and isolated 52-unit `origin/baseline@e341c50` vs `main` R1 E2E comparison (`43/52` vs `26/52` state, `9/52` vs `1/52` final `e2e`, `9–1` head-to-head, clean `working_e2e` `4/26 [15.38%]` vs `1/26 [3.85%]`, explicit `add_server_e2e` & TTFT/GPU caveats).
- **Verified checks:** `pytest -W ignore pytests/observability/ pytests/inference/test_o06_reconciliation.py` -> **`171 passed, 1 skipped`** (in `coder-O@0611d7e`), zero-leak & relative-link verification clean.

## 2026-12-19 23:55 UTC — Wave `O-07-Holdout` (Closed Holdout `24/24` Closure in Design §9.4–9.5 & Canon, `OD-012`)
- **Base revision:** `main@1c197bf` (zero code edits needed in `stackhand/observability/`; `PublicHoldoutOutcomeRow(strict=True, extra="forbid")` validated `8/8` rows `HO-01..HO-07B` with `0` rejected).
- **Delivered (`group-O-docs`):**
  - Updated `docs/design_doc.md` (§9.4–9.5), `docs/canon/decisions.md` (`RD-008`), `docs/canon/traceability.md`, and `journals/O/{progress,decisions,plan-notes}.md` with completed closed holdout `runs/o06-holdout-qwen38-27b/` (`24/24`, `closed_split_status="complete"`, `holdout_verification.status="complete"`, `reasons=[]`, `219/219` `100%` TTFT `P50 2.153s / P95 11.661s` & GPU `1.438h / $0.72`, `e2e-expected-state 15/24 = 62.50%`, `e2e 0/24`, `fmt 197/219 = 89.95%`, `3` §3.1 alerts, `24/24` `O-04` `matched, full_replay_verified=true`, `24/24` Phoenix `22.3.0` traces / `674` Relay spans, `5/5` Stand `I` + `clean-probe` untouched, `0/7` holdout R1 awaiting authors alongside `0/137` open R1).
  - Enforced strict `O-07 07.6` disclosure firewall: published ONLY the `8/8` allowlisted `{public_id, outcome}` rows (`HO-01`..`HO-07B`) + aggregate telemetry/verification; `0` holdout prompts, rubrics, replies, internal test IDs, per-case failure cards, public IPv4s, host-absolute paths, or secrets.

## 2026-12-19 17:08 UTC — Canon Reviewer Pass-1 Surgical Fixes (5 Blocking + 3 Polish Items)
- Applied all 5 blocking fixes and all 3 non-blocking polish notes from the independent read-only Canon Reviewer audit on `main@c715d35` across `docs/design_doc.md` (§9.4–9.5), `docs/canon/decisions.md` (`RD-008`), and `docs/canon/traceability.md`:
  1. Corrected `cost_and_latency.by_test` `physical_sends` max to `40` (`02-confirm-record-probes::default::r1`: `1..40` across 488 non-timeout units, `0..40` across 489) and aligned non-timeout duration sample (`min 5.703, P50 30.993, max 892.811`; all 489 `min 0.000, P50 30.943`).
  2. Replaced rounded provenance claims with exact Invariant 6 counts (`912/912` `scope`, `787/912` `event_id`/`seq`/`role`, `911/912` `trace_id`+`bundle_ref`+`sha256`; `332/333` cases with `trace_id`+`bundle_ref`, `294/333` with `event_id`/`seq`, `240/333` with judge criterion).
  3. Clarified `clean-probe` `residual` audit wording (`residual_diagnostic_verified=true`, `residual_proves_clean_rollback=false`, post-unlock `present_toolkit_paths=[]`, `post_audit_restore_diff.total_changes=2`) vs `clean` (`0-diff`, `cleanliness_proven=true`).
  4. Separated `o04-o05-live-verification.json` (`4/4` live stages + `112` Phoenix `22.3.0` Relay spans) from `E-F19c` (`470d9c1`, `155/155` live `node_isolate` offline replay) and explicitly labeled heavy local-only artifacts (`observations.jsonl`, `bundles/`, `operator_journal.sqlite`) as non-committed local artifacts.
  5. Clarified `manifest.json.sandbox_images` inherited `runs/e08-stand/manifest.json` (`ubuntu-22.04-5.15.0-204-generic`, `f823f2c5…`) vs live 18.12.2026 VPC VMs + `clean-probe` provisioned on `Ubuntu 24.04.5 LTS` (`RD-008` п. 7 / `ED-017`).
  6. Polish: aligned `NULL (подтв. 50.00%, 2/3)` / `NULL (подтв. 8.33%, 6/7)`, added §3.2 `minimal_work_path` (`n=16`, `P50=101.13 с`, `P95=152.28 с > 120 с`, `within_budget=false`), and explicitly itemized `unresolved_count=17` (`6 + 3 + 2 + 2 + 1 + 1 + 2 = 17`).

## 2026-12-19 16:50 UTC — Phase O-07 Final Live Execution, SRE Postmortems & Design §9.4–9.5 / Canon Closure
- **Code commit (`group-O-code`):** `5894c6d` (`5894c6d9a2e9c773165dce5e62d6c27fed909d7f`) — `feat(O-07): generate verified live O-06 failure bundle, SRE postmortems & Design §9.4-9.5 report (333 docs / 912 facts)` (atop `main@433d772`).
- **Delivered (`group-O-code`):**
  - Fixed live OD-002 v2 `_STATE_WRITE_EVENT_KINDS` misclassification (`state.write` != pre-consent host mutation), attached full structured provenance (`912/912` facts, `911/912` repo-relative `bundle_ref` + `bundle_sha256`, `0` host-absolute paths), and added bidirectional incident postmortem links + verification in `stackhand/observability/failures.py`, `templates/{failures_index,design_section_9_4_9_5}.md.j2`, and `pytests/observability/test_o07_failures.py` (`OD-011`).
  - Generated `338` verified Markdown artifacts under `runs/o06-qwen38-27b/`: `failures/index.md`, `333` case docs (`310 fail`, `1 incomplete` `chain/03` R1, `22 pass_with_format_error`; `+ 156` clean passes `= 489/489`), `3` Google SRE postmortems (`incidents/INC-O06-001.md`, `INC-O06-002.md`, `INC-O06-003.md`), and `design_9_4_9_5.md`.
- **Delivered (`group-O-docs`):**
  - Reproducibly updated `docs/design_doc.md` §9.4–9.5 from verified `o06-qwen38-27b` (`489/489`), `system-suite-report.json` (`40/40`), `runs/o06-clean-probe/*`, `o04-o05-live-verification.json` (`4/4` + `155/155`), `o02_t09_live_ttft_report.json`, and Group I's independent `I12` reconciliation (`Wave I-15`, `2,801/2,801`, `2,156/2,156` tokenizer parity).
  - Updated `docs/canon/decisions.md` (`RD-008` closure + Direct User Override `U-P15` PEM-only `/api/operator/traces/{trace_id}` + `O-Hotfix-3` Phoenix `22.3.0` Relay deep-links) and `docs/canon/traceability.md` (full `O-01..O-07` end-to-end traceability).
- **Verified checks:**
  - `verify_rendered_o07_bundle` (with `8` live stand public IPs from `infra/keys/topology-live.json`): **`ok=True`**, `index/file/design_doc_parity=333/333`, `fact_parity=912/912`, `link_errors=()`, `value_errors=()`, `leak_findings=()`.
  - Independent post-generation hygiene scan (`338` `.md` files): `0` host-absolute paths, `0` forbidden public IPs, `0` leak findings, `672/672` relative links valid.
  - `ruff check stackhand/observability pytests/observability`: `All checks passed!`; `ruff format --check` on touched files: `2 files already formatted`; `mypy --follow-imports=silent stackhand/observability pytests/observability`: `Success: no issues found in 16 source files`; `pytest pytests/observability/ -q`: **`153 passed, 1 skipped`**.
- **Open / Honest Boundaries (awaiting authors / v0.6):**
  - Closed/holdout split absent in frozen `0.5` (`open/partial`); R1 manual verification ledger exported `137/137`, reviewed `0/137` (awaiting human authors, non-blocking per `RD-008`); `4` §3.1 absolute alert signals (`cur-conflict`, `e2e`, `insp-clarify`, `orch-clarify-A`, `auto_rollback=False`); `11/16` `orchestrator/report/*` fixture defect scheduled for `v0.6` (`INC-O06-002`); `decision.status=pending`.

## 2026-12-19 14:04 UTC — `O-Hotfix-4` (CP-O2 Scenario 3 Sync with `U-P14b` Relay URLs & `U-P15` Trace Inspector)
- **Code commit (`group-O-code`):** `7cbdf6b` (`7cbdf6b72a6bb15119b0ae657493a326dcb7c616`) — `test(O): sync CP-O2 Scenario 3 with Phoenix 22.3.0 Relay URLs (U-P14b) and operator trace inspector (U-P15)` (atop `main@ad38301`).
- **Delivered:** Updated `pytests/observability/test_cp_o2_acceptance.py` Scenario 3 to mock `GET /v1/projects -> UHJvamVjdDox` + Relay span IDs (`U3Bhbjo...==`), verify Phoenix 22.3.0 Relay trace & `?selectedSpanNodeId=...%3D%3D` deep links, verify `U-P15` tester-grade diagnostics + non-vacuous PEM/`ssh_key`/`phoenix_api_key` scrubbing on `/api/operator/traces/{trace_id}`, and retain strict minimization on `/api/operator/{overview,requests}`.
- **Verified checks:** `ruff format --check` (`1 file already formatted`), `ruff check` (`All checks passed!`), `mypy --follow-imports=silent stackhand/observability pytests/observability` (`Success: no issues found in 16 source files`), `pytest pytests/observability/ -v` (**`152 passed, 1 skipped in 13.63s`**).

## 2026-12-19 13:23 UTC — Live Hotfix `O-Hotfix-3` (Arize Phoenix 22.3.0 Relay Project & Span Node ID Deep-Links) — MERGED (`main@ad38301`)
- **Code commit (`group-O-code`):** `7d3c2f3` (`7d3c2f36d0e6bce4c3887ff9413b2f7ab6f951ea`) — `fix(O): add Phoenix 22.3.0 Relay project and span node ID deep-link helpers (O-Hotfix-3)` (atop `main@9370160`).
- **Delivered:** `PhoenixFetchResult.span_node_ids`, `resolve_phoenix_project_node_id`, and `build_phoenix_trace_url` in `stackhand/observability/phoenix.py` (`__init__.py` untouched, client import firewall intact) + 4 offline test methods in `pytests/observability/test_o01_helpers.py` (`OD-010`).
- **Verified checks:**
  - Read-only live Phoenix `22.3.0` (`http://127.0.0.1:6006`): `default -> UHJvamVjdDox`, trace `588430c759accea0ce47d630bca6aeb9`, `48/48` spans mapped identically in `httpx` & `phoenix_client` (`f633543d0c79e6d4 -> U3BhbjoxMjg5MA==`), valid trace & `?selectedSpanNodeId=U3BhbjoxMjg5MA%3D%3D` URLs.
  - `ruff format --check` (`2 files already formatted`), `ruff check` (`All checks passed!`), `mypy --follow-imports=silent stackhand/observability pytests/observability` (`Success: no issues found in 16 source files`), `pytest pytests/observability/ -v` (**`152 passed, 1 skipped in 14.10s`**).

## 2026-12-19 08:08 UTC — Live Dry-Run Hotfix `O-Hotfix-2` (Public O-07 Prose Sanitization) — MERGED (`main@d5e5662`)
- **Code commit (`group-O-code`):** `885edf2` (`885edf26d780581ef69f8073410d450958491718`) — `fix(O): sanitize IPv4 and secret patterns in O-07 public Markdown prose (O-Hotfix-2)` (atop `main@52ee7f4`).
- **Delivered:** `sanitize_public_prose_for_markdown` applied at untrusted free-text public rendering boundaries in `stackhand/observability/failures.py` (`safe_log.py` & `scan_public_markdown_for_leaks` strictly untouched/unweakened) + `incidents/*.md` scan in `verify_rendered_o07_bundle` + 2 comprehensive regression tests in `pytests/observability/test_o07_failures.py` (`OD-009`).
- **Verified checks:**
  - Read-only live dry-run on `runs/o06-qwen38-27b/` (rendered to `/tmp`, cleaned up): `213` files rendered with `enforce_leak_check=True` -> `verify_rendered_o07_bundle` **`ok=True`**, `index/file/design_doc_parity=211/211`, `fact_parity=584/584`, `link_errors=()`, `value_errors=()`, **`leak_findings=()` (0 leaks)** (`4` IP-redacted files, `0` false-positive `[redacted]` files).
  - `ruff format --check` (`2 files already formatted`), `ruff check` (`All checks passed!`), `mypy --follow-imports=silent stackhand/observability pytests/observability` (`Success: no issues found in 16 source files`), `pytest pytests/observability/ -v` (**`148 passed, 1 skipped in 13.70s`**).

## 2026-12-18 22:06 UTC — Live Hotfix `O-Hotfix-1` (Auth-Scheme Secret Detector False Positive Fix) — MERGED (`main@9c3a05f`)
- **Code commit (`group-O-code`):** `0fb9e23` (`0fb9e2306e5379f77131bb3e0c97234d4d67b58c`) — `fix(O): tighten auth-scheme secret detector to avoid natural-language false positives (O-Hotfix-1)`.
- **Delivered:** Single shared `has_auth_scheme_secret` in `stackhand/observability/safe_log.py` (re-exported in `__init__.py`, reused in `replay_bundle.py`, 0 duplicate `_AUTH_SCHEME_RE` remaining) + 33 prose & real-credential regression tests in `test_o01_helpers.py` & `test_o04_bundle.py` (`OD-008`).
- **Verified checks:** `ruff format --check` (`5 files already formatted`), `ruff check` (`All checks passed!`), `mypy --follow-imports=silent stackhand/observability pytests/observability` (`Success: no issues found in 16 source files`), `pytest pytests/observability/ pytests/app/test_o01_observability.py pytests/app/test_secret_scrubbing.py` (`162 passed, 1 skipped in 15.26s`).

## 2026-12-18 20:46 UTC — Checkpoint CP-O2 Joint Cross-Group Reconciliation (`O-04 || O-05 -> O-06 -> O-07`) — MERGED (`main@511f6d7`)
- **Code commit (`group-O-code`):** `bce1fe3` (`bce1fe362569964023b1e8c12625f13c99e147d2`) — `test(O): close CP-O2 joint reconciliation suite (O-04 || O-05 -> O-06 -> O-07) and O-07 E-F14 adapter fixes` (atop `main@4157622` with `I-14`, `E-F16`, `E-F17`).
- **Delivered:** `pytests/observability/test_cp_o2_acceptance.py` (all 4 real cross-group reconciliation scenarios), `stackhand/observability/failures.py` (Group O Bugs #3, #4, #5 fixed with 100% backward compat & clean client import firewall), `pytests/observability/test_o07_failures.py` (+3 targeted seam regression tests).
- **Verified checks:**
  - `ruff format --check` (changed files) & `ruff check stackhand/observability pytests/observability`: `All checks passed!`
  - `mypy --follow-imports=silent stackhand/observability pytests/observability`: `Success: no issues found in 16 source files`
  - `pytest pytests/observability/ -v`: **`113 passed, 1 skipped in 13.15s`** (35 CP-O1 + 6 CP-O2 + 32 O-01 + 27 O-04 + 13 O-07; 1 gated live-stand skip).
  - Cross-group CP-O2 reconciliation matrix (9 files across `O`, `E`, `U`, `I`): **`187 passed, 1 skipped` (0 failures)**.
  - All 6 CP-O2 seam bugs (`I-14` manifest `model.version="Q8_0"`, `E-F16` 3-way GPU honesty, Group O `failures.py` nested cost / v2 MDV+pointers / R1 ledger aliases, `E-F17` non-42 `seed` propagation) verified RESOLVED end-to-end.
- **Deferred checks (with triggers):**
  - Live stand verification at 23:00 MSK: `STACKHAND_LIVE_STAND=1` Phoenix parity (`O-01-T04`), `I-12b` live 4-role `O-02-T09` TTFT report, live 489-run `Qwen3.8-27B` `3/2/1` `O-06` eval + blocking 40/40 `system` + `clean-probe` audit, followed immediately by live `O-07` bundle generation (`failures/index.md`, `failures/<case_id>.md`, postmortem, R1 `0/N` ledger, and `docs/design_doc.md` §9.4–9.5 updates).

## 2026-12-18 19:39 UTC — Checkpoint CP-O1 Cross-Group 35-Check Integration & Acceptance (`O-01-T01..O-03-T13`) — MERGED (`main@a15d3c6`)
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

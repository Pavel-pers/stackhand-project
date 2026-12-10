# Group H (Handles, Toolkits & Telegraf) — Progress Log

## Current Status
- **Completed Phase:** `H-P1` (H01–H03, H06) — awaiting Root merge into `main`
- **Next Phase:** `H-P2` (H04, H09, H10, type B part of H11–H12) — ready to launch immediately after Root merges `H-P1`
- **Latest `group-H-code` commit:** `68158544b082e660fcbb22aabfeb3497a99325c0` (`6815854`, merged `main@d665a72`; `main@2493df8` adds only `models/inference/metadata/`, zero overlap)
- **Worktrees:**
  - Senior (docs/journals only): `/Users/ppers/self-projects/stackhand-worktrees/senior-H` (`group-H-docs`)
  - Coder (application code): `/Users/ppers/self-projects/stackhand-worktrees/coder-H` (`group-H-code`)
- **Owned Code Paths:** `stackhand/handles/`, `pytests/handles/`

## Phase Tracker
| Phase | Scope (Tasks) | Status | Code Commit | Docs Commit | Key Checks |
|---|---|---|---|---|---|
| H-P1 | H01–H03, H06: 36-handle catalog, strict Pydantic schemas, Russian descriptions, semantic validation & exact 9-row dictionary, `Observation`/`HandleError` + excerpt-aware ~2k token truncation, inspector checklist | Ready for Merge | `6815854` | pending commit | H-P1-T01..T10 (40/40 handles tests, 85/85 repo tests, ruff + mypy green) |
| H-P2 | H04, H09, H10, part H11–H12: AsyncSSH transport, preflight, 12 `insp.*`, 10 type B handles | Pending | — | — | H-P2-T01..T12 |
| H-P3 | H05: Clean-VM install probe (`clean-probe`, `164.92.107.75`) & §11 timeout proposal | Pending (depends on H-P2, E-F01) | — | — | H-P3-T01..T08 |
| H-P4 | H07: Telegraf profiles (17 `src`), manifests, JSONL observations & coverage proofs | Pending (depends on H-P3 + Root §11 timeout decision) | — | — | H-P4-T01..T09 |
| H-P5 | H08, finish H11–H12: 14 type A history handles + all 24 working handles | Pending (depends on H-P2, H-P4) | — | — | H-P5-T01..T15 |
| H-P6 | H13–H14: System install, rollback, receipts, uninstall & re-add boundary | Pending (depends on H-P3, H-P4, H-P5) | — | — | H-P6-T01..T12 |
| H-P7 | H15: End-to-end real-data acceptance with A, I, U, E | Pending (depends on H-P1..H-P6, E-F04, A, I, U) | — | — | H-P7-T01..T12 |

## Completed Phase History

### Phase H-P1 (2026-12-10)
- **Implemented Modules (`stackhand/handles/`):**
  - `catalog.py`: All 36 canonical handles (14 A + 10 B + 12 `insp.*`, including H12 additions `host.log_errors`, `host.ssh_access`, `web.cert_expiry`), `CATALOG`, `HANDLES_BY_NAME`, `available`, `get_handle`, `normalize_tags`, strict Pydantic argument models with pure Russian function/field descriptions, `Window`, `IsoDatetimeStr`, `tool_schema()`.
  - `results.py`: `Observation`, `HandleError`, `HandleResult`, `no_data`, `infra_error`, `invalid_param`, `excerpt_entry`, explicit non-recursive `wire()`, excerpt-aware and tabular `bounded(count_tokens, limit=2000)`.
  - `validation.py`: All 9 exact `comment`/`example` rows from `docs/canon/design/handle-argument-errors.md`, `HANDLE_SEMANTIC_CHECKS` for all 36 handles, `ValidationContext`, `validate_handle_arguments`.
  - `checklist.py`: All 6 inspector categories from `docs/canon/architecture/handles.md`, `INSPECTOR_CHECKLIST`, `expected_checks`, `checklist_for_inspection`, `unsupported_tags_for_components`, order-independent `evaluate_trajectory`.
  - `__init__.py`: Explicit 48-symbol public API (`__all__`).
- **Verification (`pytests/handles/`):**
  - `H-P1-T01` through `H-P1-T10` all verified with 40 pytest tests (plus direct canon oracle tests against `contracts/handles.md`, `design/handle-argument-errors.md`, `architecture/handles.md`, legacy `tests/_generator/common.py`, and all 14 E02 contract examples).
  - Full repo test tree (`pytests/handles/` + `pytests/inference/`): **85 passed in 1.25s** (0 failed, 0 skipped).
  - `ruff check stackhand/handles pytests/handles`: **All checks passed!**
  - `mypy stackhand/handles pytests/handles`: **Success: no issues found in 10 source files**.
- **Deferred Checks (with explicit triggers in `plan-notes.md`):**
  - Joint A dispatcher integration (`A-02`, `H-P7-T06..T07`).
  - Real Group I model tokenizer measurement for ~2k token budget (`I-2`, `H-P5`/`H-P7-T08`).
  - Live SSH/SFTP execution and remote host metadata (`H-P2`, `H-P5`, `H-P7`).
- **Coder Hygiene:** Phase H-P1 coder (`55ee2c7b-a54b-447a-833c-bf4a5ea31ae2`) terminated after final verification.

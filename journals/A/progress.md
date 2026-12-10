# Group A — Progress Journal

## Current Status
- **Active Wave:** **Wave `A-11` (`SessionBudgetRegistry.clear()` Public Eval-Sandbox Reset API)** — **COMPLETED & ready for merge into `main`!**
- **Code Branch:** `group-A-code` @ `6350c7c` (cleanly on top of `main@b6ab3aa`)
- **Docs Branch:** `group-A-docs` (journals updated for Wave `A-11`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History (18/18 Planned Tasks + Post-A-07 Waves)

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo, `ruff` & `mypy` clean |
| `A-02` | A03–A05 | **Merged** (`fdc647a`) | `0682512` | `dc498df` | 110/110 Group A, 383/383 repo, `ruff` & `mypy` clean; closed `DC-A01-02b` |
| `A-03` | A06, A09, A13 | **Merged** (`5a87d6b`) | `03d1c13` | `de44c12` | 144/144 Group A, 466/466 repo, `ruff` & `mypy` clean; closed `DC-A02-01` |
| `A-04` | A07, A08, A14 | **Merged** (`6ac1ce4`) | `abd0b89` | `4c7c1b8` | 170/170 Group A, full repo green, `ruff` & `mypy` clean; closed `DC-A03-03` & `DC-A02-02a` |
| `A-05` | A10, A11, A15, A16 | **Merged** (`11fd6ea`) | `c033749` | `d6dd5ad` | 201/201 Group A, 617/617 repo, `ruff` & `mypy` clean; closed `DC-A02-02b` |
| `A-06` | A12 | **Merged** (`0a71740`) | `c60678f` | `a385461` | 236/236 Group A, 710/710 repo, `ruff` & `mypy` clean; closed `DC-A05-01` + `H-P5` guard |
| `A-07` | A17, A18 | **Merged** (`68b70c2`) | `2cd33f7` | `b2564be` | 258/258 offline Group A + 4/4 live L40 (9/9 turns `format_valid=True`), 805/805 full repo offline, `ruff` & `mypy` clean; closed `DC-A04-02`, `DC-A03-02`, `DC-A04-01`, `DC-A05-02`, local real-`H-P6` `DC-A06-01` + `AD-016` |
| `A-E17-Opt` | `context.py` fix + `actions.py` + 3 candidates | **Merged** (`392d1bf`) | `392d1bf` | `deb7419` | 267/267 offline Group A, 913/913 full repo CPU-only, `ruff` & `mypy` clean (56 files); 3 candidate sets screened live in `E-F08` |
| `A-09` | Audit hygiene & dedup (`add_graph`, `executor`, `work_graph`, `__all__`, casts, logging) | **Merged** (`26ab274`) | `26ab274` | `8478929` | 278/278 offline Group A, 934/934 full repo CPU-only, `ruff` & `mypy` clean (57 files); 0 diff on prompts |
| `A-10` | Promote `cand_3_compact_zeroshot` + 3 cherry-picks; adopt public `build_manifest_for_intent` | **Merged** (`bd0c79a`) | `bd0c79a` | `17a1452` | 281/281 offline Group A + 153/153 `eval`+`integration`, `ruff` & `mypy` clean (57 files); default prompt tokens 6,023 → 4,479 (-25.6%); 0 `_build_manifest_for_intent` calls |
| `A-11` | Public `SessionBudgetRegistry.clear()` for `U-P10` / Group S eval sandbox reset | **Completed (awaiting merge)** | `6350c7c` | `b6ab3aa` | **283/283 offline Group A + 26/26 cross-group consumer tests**, `ruff` & `mypy` clean (57 files) |

## Latest Wave Verification Summary (`A-11`, `6350c7c` on `main@b6ab3aa`, CPU-only)
- **Public Reset Contract (`stackhand/agents/runtime.py`, `AD-022`):**
  - Added public `SessionBudgetRegistry.clear(self) -> None` calling `self._budgets.clear()` (consistent with `SessionBudgetRegistry`'s lock-free single-threaded asyncio event-loop model shared with `SessionCallBudget`).
- **Automated Verification (`6350c7c`, 100% CPU-only):**
  - `git merge --no-edit main` → `Already up to date.` (`main@b6ab3aa`)
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 57 source files`
  - `pytest pytests/agents --disable-warnings` → **`283 passed, 4 skipped, 5 warnings in 22.47s`** (incl. 2 new tests in `test_budget_retry_preflight_a06.py`)
  - Cross-group consumers (`test_outcomes_u11.py`, `test_frontend_integration.py`, `test_cp1_vertical_slice.py`) → **`26 passed in 4.15s`**.

## Latest Wave Verification Summary (`A-10`, `bd0c79a` on `main@17a1452`, CPU-only)
- **Default Production Prompt Promotion (`stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md`, `AD-021`):**
  - Promoted `E-F08` empirical winner `cand_3_compact_zeroshot` (live L40 RB `20/21 = 95.2%` [+23.8 pp], Combined `23/38 = 60.5%`, 100% Axis 1 & Axis 2, `-13.9%` screening prompt tokens) merged with **only 3 surgical `cand_2_grounded` cherry-picks**: (a) user-facing hygiene (`ask-user`/replies free of internal server IDs, handle names, raw error codes), (b) strict grounding on empty/error/timeout handle returns (no fabrication/extrapolation, host reachability vs log permissions), (c) full delegation scope/windows + active Nginx/Apache HTTPS scope qualifier for TLS checks.
  - Real `Qwen3.8-27B` GGUF raw token counts (`ContextBudgetGate` `allowed=True` for all 4 roles):
    - `orchestrator`: `1,963 → 1,658` (-15.5%)
    - `local_agent`: `1,522 → 1,177` (-22.7%)
    - `inspector`: `1,013 → 810` (-20.0%)
    - `curator`: `1,525 → 834` (-45.3%)
    - **Total:** **`6,023 → 4,479` (-1,544 / -25.6% vs old baseline; -45.4% vs `cand_2_grounded`)**, 16/16 unique SHA-256 hashes, `candidates/**` untouched.
- **Public `H-P9` Manifest API Adoption (`stackhand/agents/add_graph.py`, `AD-021`):**
  - Replaced private `installer._build_manifest_for_intent(...)` (and private `_manifest_builder`/`_observation_profile_resolver` checks) with public `installer.build_manifest_for_intent(preview_intent)`. Verified **0** `_build_manifest_for_intent` references in `stackhand/agents/`.
- **Automated Verification (`bd0c79a`, 100% CPU-only):**
  - `git merge --no-edit main` → `Already up to date.` (`main@17a1452`)
  - `git diff main -- stackhand/agents/prompts/candidates/` → empty (0 changes)
  - `grep -rn "_build_manifest_for_intent" stackhand/agents/` → `0 matches`
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 57 source files`
  - `pytest -q pytests/agents --disable-warnings` → **`281 passed, 4 skipped, 0 failed`**
  - `pytest -q pytests/eval pytests/integration --disable-warnings` → **`153 passed, 0 failed`**.

## Latest Wave Verification Summary (`A-09`, `26ab274` on `main@8478929`, CPU-only)
- **Journal Safety & Secret Scrubbing (`stackhand/agents/add_graph.py`, `AD-020`):**
  - Unified all 10 pre-install `add.step` call sites onto `_safe_journal_add_step(..., credentials=_resolve_transport_credentials(deps, runtime), needs_reconciliation_on_failure=False)` with recursive `_scrub_value_for_credentials` and safe `JournalStorageError` handling; preserved `needs_reconciliation_on_failure=True` across all 16 A12 `install_toolkit`/`save_server` calls; removed duplicate `_record_add_step_safe`.
- **Sync/Async Dispatcher & Delegate Catch Dedup (`executor.py`, `work_graph.py`, `AD-020`):**
  - Extracted `_PreparedAdmittedExecution` + `_prepare_admitted_execution(...)` shared by `dispatch_turn` and `adispatch_turn`.
  - Extracted `_handle_delegate_exception(...)` shared by both `execute_delegate` exception branches (`custom_delegate_handler` & real A-04 subgraph), preserving `CancelledError` & `JournalStorageError` propagation.
- **Export & Type Hygiene (`actions.py`, `context.py`, `projections.py`, `roles.py`, `serialization.py`, `state.py`, `local_agent.py`, `acceptance.py`, `test_live_l40_prompts_a07.py`):**
  - Added explicit sorted `__all__` to all 6 submodules (verified 100% parity against AST definitions & `stackhand.agents` re-exports); removed 3 redundant `cast(...)` calls; replaced debug `print(...)` with `logging.getLogger(__name__).info(...)`.
- **Automated Verification (`26ab274`, 100% CPU-only):**
  - `git merge --no-edit main` → `Already up to date.` (`main@8478929`)
  - `git diff main -- stackhand/agents/prompts/` → empty (0 changes)
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 57 source files`
  - `pytest pytests/agents -v --disable-warnings` → **`278 passed, 4 skipped`** (incl. 11 new tests in `test_hygiene_and_dedup_a09.py`)
  - `pytest --disable-warnings` (entire repo) → **`934 passed, 4 skipped, 0 failed`** in `230.68s`.

## Latest Wave Verification Summary (`A-E17-Opt`, `392d1bf` on `main@deb7419`, CPU-only)
- **Bugfix (`stackhand/agents/context.py`, `AD-018`):**
  - Replaced JSON-serialized `RejectedAttemptEvent` in `AIMessage.content` (root cause of 100% of 27B orchestrator format failures and 41% of 35B-A3B format failures via JSON mimicking) with clean non-JSON Russian text via `format_rejected_attempt_summary(...)` (all 5 cases, escaped `<`/`>`/`&`/`{`/`}`, 0 `{`/`}`/`"arguments"`/`"count"`/`"name"`/`null`, 0 secret leaks).
  - Added recency-anchored tail diagnostic via `format_tail_rejection_marker(active_diagnostic)` (prefix `REJECTED_ACTION_MARKER`, compact summary without schema dump + `REJECTED_TAIL_INSTRUCTION`) ONLY on the tail rejected attempt while diagnostic is active; historical rejected attempts & post-acceptance turns revert cleanly to bare `REJECTED_ACTION_MARKER` (strict D1→D2→d3 isolation).
  - Coordinated proactively with Senior I (`group-I-code@0cb11f6`, merged in `main@deb7419`) on backwards-compatible `.startswith(REJECTED_ACTION_MARKER)` in `stand_check.py` & `test_scripted_and_interfaces.py`.
- **Action Descriptions (`stackhand/agents/actions.py`, `AD-019`):**
  - Strengthened all 11 `ROLE_ACTION_SPECS` descriptions to explicitly enforce native tool calling and warn that plain text outside a tool call is never delivered, with zero schema/parameter regressions.
- **3 Prompt Candidate Sets + Loader (`stackhand/agents/prompts/`, `AD-019`):**
  - Baseline `stackhand/agents/prompts/{orchestrator,local_agent,inspector,curator}.md` left **100% untouched**.
  - Created 12 candidate files under `stackhand/agents/prompts/candidates/{cand_1_bookended,cand_2_grounded,cand_3_compact_zeroshot}/` + `STACKHAND_PROMPT_CANDIDATE` env/kwarg loader (`load_prompt_set`, `list_prompt_candidates`, `resolve_prompt_candidate`, `AVAILABLE_PROMPT_CANDIDATES`).
  - Real `Qwen3.8-27B` GGUF `ContextBudgetGate` token counts across all 4 roles:
    - `baseline`: **6,023** (`orch=1963`, `local=1522`, `insp=1013`, `cur=1525`)
    - `cand_1_bookended`: **6,533** (`orch=2086`, `local=1764`, `insp=1282`, `cur=1401`)
    - `cand_2_grounded`: **8,198** (`orch=2805`, `local=2341`, `insp=1487`, `cur=1565`)
    - `cand_3_compact_zeroshot`: **3,641** (`orch=1328`, `local=938`, `insp=665`, `cur=710`) — **-55.6% vs `cand_2_grounded`**, **-39.5% vs `baseline`**.
- **Automated Verification (`392d1bf`, 100% CPU-only):**
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 56 source files`
  - `pytest pytests/agents -v --disable-warnings` → **`267 passed, 4 skipped`** (4 gated `STACKHAND_LIVE_L40=1` tests)
  - `pytest --disable-warnings` (entire repo) → **`913 passed, 4 skipped, 0 failed`** in `210.04s`.

## Final Verification Summary (Phase A-07)
- **Offline Automated Verification (`2cd33f7` on `main@b2564be`):**
  - `ruff check stackhand/agents pytests/agents` → `All checks passed!`
  - `mypy stackhand/agents pytests/agents` → `Success: no issues found in 55 source files`
  - `pytest pytests/agents -v --disable-warnings` → **`258 passed, 4 skipped`** (4 skips are strictly gated `STACKHAND_LIVE_L40=1` tests; 0 failed).
  - `pytest --disable-warnings` (entire repo: A-01..A-07, U-P1..U-P7, H-P1..H-P6, I-1..I-6 Pt1, E-F01..E-F05, CP1/CP2 integration) → **`805 passed, 4 skipped, 0 failed`**.
  - Covered all 15 check rows of `docs/plans/A/A-07.md`, `AD-016` out-of-the-box `SystemToolkitInstaller` auto-resolution, `WaitMismatchError` + all 5 wait-point kinds for Group E (`E11`/`E13`), `U14` replay export, and `build_i10_four_role_reference_inputs` for Group I (`I10`/`I11`, real `ContextBudgetGate` token counts: orchestrator `3,084`, local_agent `11,151`, local_agent+1-handle `11,220`, inspector `3,314`, curator `2,541` — all well under `57,344`).
- **Live L40 Ollama Verification (`STACKHAND_LIVE_L40=1`, `http://127.0.0.1:11434`, `stackhand-qwen38-27b:q8`, `think="low"`, Ollama `0.40.21`):**
  - **`4/4 passed` (9/9 live model turns `format_valid=True`, 0 prompt edits needed!)**:
    - `orchestrator.md` (`A13`): passport answer (0 `delegate`), `delegate("web-01")`, report turn preserving **both date and time** (`10 декабря 2026 в 06:15 UTC`, verifying CP1 UX fix live!), `24 %`, `worker`, 0 handle names.
    - `local_agent.md` (`A14`): valid `host.load_peaks` with `window` parsed as `dict` (live confirmation of `H-P4` `$ref` inlining on Ollama `0.40.21`!), then `answer` preserving date+time, 18:10–18:20 MSK, `87 %` / `94 %`, human source.
    - `inspector.md` (`A15`): turn-1 `ask-user` naming `/backup` & `/mnt/nas/pg/base.dump`, 0 internal `insp.*` names.
    - `curator.md` (`A16`): `QA` asking house number for Tverskaya 12 conflict; `confirmation` passing all word limits (3/6/6 words) & exact tag keys; `deny` on «Уберите тег docker».
- **VPS Mutex Respected & Remaining Stand-Level Scope:**
  - Zero SSH connections to `clean-probe` or the 6 DigitalOcean stand VMs during `A-07` (`H-P7` owns `clean-probe`, `E-F06` owns the 6 stand VMs). Full real `H-P6` `SystemToolkitInstaller` install, confirmed mid-install rollback (bit-exact inventory restoration with foreign files preserved), and `SystemServerRemover` deletion verified locally on embedded AsyncSSH `AcceptanceLifecycleHost`; live remote-VPS e2e & full-corpus baseline eval belong to CP3 / `H-P7` / `E-F06` / `I-6`.

# Group A — Progress Journal

## Current Status
- **Active Phase:** **ALL 7 GROUP A PHASES (`A-01`..`A-07`, Tasks `A01`..`A18`) COMPLETED!** (Phase `A-07` ready for merge into `main`)
- **Code Branch:** `group-A-code` @ `2cd33f7` (cleanly merged with `main@b2564be`, incl. `H-P1..H-P6`, `U-P1..U-P7`, `I-1..I-6 Pt1`, `E-F01..E-F05`)
- **Docs Branch:** `group-A-docs` (journals committed for `A-07`)
- **Owned Paths:** `stackhand/agents/`, `pytests/agents/`

## Phase Roadmap & History (18/18 Tasks Complete)

| Phase | Tasks | Status | Code Commit | Base `main` | Notes |
|---|---|---|---|---|---|
| `A-01` | A01, A02 | **Merged** (`4fdf7d4`) | `5fdf256` | `eb2e0c4` | 47/47 Group A, 151/151 repo, `ruff` & `mypy` clean |
| `A-02` | A03–A05 | **Merged** (`fdc647a`) | `0682512` | `dc498df` | 110/110 Group A, 383/383 repo, `ruff` & `mypy` clean; closed `DC-A01-02b` |
| `A-03` | A06, A09, A13 | **Merged** (`5a87d6b`) | `03d1c13` | `de44c12` | 144/144 Group A, 466/466 repo, `ruff` & `mypy` clean; closed `DC-A02-01` |
| `A-04` | A07, A08, A14 | **Merged** (`6ac1ce4`) | `abd0b89` | `4c7c1b8` | 170/170 Group A, full repo green, `ruff` & `mypy` clean; closed `DC-A03-03` & `DC-A02-02a` |
| `A-05` | A10, A11, A15, A16 | **Merged** (`11fd6ea`) | `c033749` | `d6dd5ad` | 201/201 Group A, 617/617 repo, `ruff` & `mypy` clean; closed `DC-A02-02b` |
| `A-06` | A12 | **Merged** (`0a71740`) | `c60678f` | `a385461` | 236/236 Group A, 710/710 repo, `ruff` & `mypy` clean; closed `DC-A05-01` + `H-P5` guard |
| `A-07` | A17, A18 | **Completed (awaiting merge)** | `2cd33f7` | `b2564be` | **258/258 offline Group A + 4/4 live L40 (9/9 turns `format_valid=True`!)**, **805/805 full repo offline**, `ruff` & `mypy` clean across 55 files; closed `DC-A04-02`, `DC-A03-02`, `DC-A04-01`, `DC-A05-02`, & local real-`H-P6` `DC-A06-01` + `AD-016` CP2 seam! |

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

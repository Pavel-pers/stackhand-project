# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F01` **COMPLETE** (awaiting Root merge into `main` before starting `E-F02`)
- **Latest `main` merged in `coder-E`:** `eb2e0c4`
- **Latest `group-E-code` commit:** `a7c759fbc82b188d2a65f6a313cd97af919bcec9` (`a7c759f`)
- **Active Branch (`senior-E`):** `group-E-docs`

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | Ready for merge | `a7c759f` | pending commit | **All 7 acceptance tests (`F01-T01..T07`) PASS** — 109/109 repo `pytests/` pass (24 new Group E + 40 Group H + 45 Group I), `ruff check` clean, live `clean-probe` (`164.92.107.75`) verified (`F01-T06` & `F01-T07`) | Zero deferred checks. Actual `clean-probe` disk is 28.89 GiB (2 vCPU, 3.82 GiB RAM, Ubuntu 22.04.5 LTS, kernel `5.15.0-204-generic`); recorded faithfully in `runs/e07-clean-probe/manifest.json` & `before.json`. Handoff to Group H (`H-P3`/`H05`/`H07`) ready upon merge to `main`. |
| `E-F02` | E02, E03, E04 | Next | — | — | — | Ready to start once E-F01 merges to `main` (H-P1 already merged at `eb2e0c4`; check A01/U02 availability on `main` + canon) |
| `E-F03` | E05, E06, E12 | Not started | — | — | — | Trigger P-E03: canon update for RD-001 (`codex exec` judge) BEFORE starting E-F03 |
| `E-F04` | E08, E09, E10 | Not started | — | — | — | Uses 6 stand VPSes (`infra/topology.json`) + H07/H13/H14 + U05 |
| `E-F05` | E16, E14 | Not started | — | — | — | Replay & reproducible `runs/<id>/` |
| `E-F06` | E11, E13, E15 | Not started | — | — | — | System suite, 7 chains, baseline admission |
| `E-F07` | E17, E18 | Not started | — | — | — | Two comparable baseline cycles on L40 + release verification |

# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F02` (E02, E03, E04 — executable v0.5 eval dataset, `config.yaml` + `fixtures/` + chains + deterministic `test_hash` + package validator)
- **Parallel Canon Task:** `canon-E-codex-judge` branch for Root Decision `RD-001` (`codex exec` `gpt-6.2-astra` `low` replacing Claude/LiteLLM before `E-F03`)
- **Latest `main` revision:** `fab4475` (includes all 5 Phase-1 merges: `I-1`, `H-P1`, `U-P1`, `A-01`, `E-F01` — 175/175 tests passing)
- **Active Branch (`coder-E`):** `group-E-code`
- **Active Branch (`senior-E`):** `group-E-docs`

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | All 7 acceptance tests (`F01-T01..T07`) PASS; 175/175 full repo tests pass on `main`; live `clean-probe` (`164.92.107.75`) verified & handed off to Group H | Zero deferred checks. `.DS_Store` filter hygiene to be added in `E-F02`. |
| `E-F02` | E02, E03, E04 | **In progress** | — | — | Starting fresh Phase E-F02 coder against `main@fab4475` (`stackhand.agents`, `stackhand.handles`, `stackhand.app` all available on `main`) | Covers `F02-T01..T13`, 160 `0.4.1` leaves / 232 variants migration traceability + 44 new `0.5` / chain variants |
| `E-F03` | E05, E06, E12 | Not started | — | — | — | Blocked on E-F02 + `canon-E-codex-judge` merge + A/I/U runner hooks |
| `E-F04` | E08, E09, E10 | Not started | — | — | — | Uses 6 stand VPSes (`infra/topology.json`) + H07/H13/H14 + U05 |
| `E-F05` | E16, E14 | Not started | — | — | — | Replay & reproducible `runs/<id>/` |
| `E-F06` | E11, E13, E15 | Not started | — | — | — | System suite, 7 chains, baseline admission |
| `E-F07` | E17, E18 | Not started | — | — | — | Two comparable baseline cycles on L40 + release verification |

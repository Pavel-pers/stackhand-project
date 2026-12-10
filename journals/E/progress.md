# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F02` **COMPLETE** (awaiting Root merge into `main` before starting `E-F03`)
- **Latest `main` merged in `coder-E`:** `dc498df`
- **Latest `group-E-code` commit:** `01d6762492e4ea805749127985017f86389ed2e6` (`01d6762`)
- **Active Branch (`senior-E`):** `group-E-docs`

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | All 7 acceptance tests (`F01-T01..T07`) PASS; live `clean-probe` (`164.92.107.75`) verified & handed off to Group H | Zero deferred checks |
| `canon-E-codex-judge` | RD-001 | **Merged (`main@3a059d0`)** | — | `204eaa3` | 10 Group E docs aligned to `codex exec` (`codex-cli 0.172.0`, `gpt-6.2-astra`, `low`); independently `APPROVED` by `canon-reviewer` | Zero cross-group impact |
| `E-F02` | E02, E03, E04 | **Ready for merge** | `01d6762` | pending commit | **All 13 acceptance tests (`F02-T01..T13`) + all E01 regressions (`F01-T01..T04`) PASS** — **300/300 full repo `pytests/` pass**, `ruff check` clean, `inventory verify tests --baseline-ref dfce642` `[OK]`, `.DS_Store` hygiene fixed | Live LLM/judge/sandbox execution belongs to `E-F03..E-F07` (out of scope for `E-F02`) |
| `E-F03` | E05, E06, E12 | Next | — | — | — | Requires `E-F02` merged + A production nodes (`A-02`+) + I client/scripted model (`I-3`/`I-4`) + U journal (`U-P1`/`U-P2`) |
| `E-F04` | E08, E09, E10 | Not started | — | — | — | Uses 6 stand VPSes (`infra/topology.json`) + H07/H13/H14 + U05 |
| `E-F05` | E16, E14 | Not started | — | — | — | Replay & reproducible `runs/<id>/` |
| `E-F06` | E11, E13, E15 | Not started | — | — | — | System suite, 7 chains, baseline admission |
| `E-F07` | E17, E18 | Not started | — | — | — | Two comparable baseline cycles on L40 + release verification |

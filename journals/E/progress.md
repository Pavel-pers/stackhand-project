# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F03` **COMPLETE** (awaiting Root merge into `main` before starting `E-F04`)
- **Latest `main` merged in `coder-E`:** `de44c12`
- **Latest `group-E-code` commit:** `155550f29885104e7e673b2fb79bc935b1ea1a33` (`155550f`)
- **Active Branch (`senior-E`):** `group-E-docs`

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | `F01-T01..T07` PASS incl. live `clean-probe` (`164.92.107.75`) | Zero deferred checks |
| `canon-E-codex-judge` | RD-001 | **Merged (`main@3a059d0`)** | — | `204eaa3` | 10 Group E docs aligned to `codex exec` (`codex-cli 0.172.0`, `gpt-6.2-astra`, `low`); `APPROVED` by `canon-reviewer` | Zero cross-group impact |
| `E-F02` | E02, E03, E04 | **Merged (`main@e710eb4`)** | `01d6762` | `b0b361b` | `F02-T01..T13` + E01 regressions PASS; 383/383 repo tests pass on `main` | Zero local deferred checks |
| `E-F03` | E05, E06, E12 | **Ready for merge** | `155550f` | pending commit | **All 12 acceptance tests (`F03-T01..T12`) PASS** — **432/432 full repo `pytests/` pass**, `ruff check` clean, wired directly to real `A-02`, `I-3`/`I-4` (`ScriptedAttemptClient`), `H-P1`/`H-P2`, `U-P1..P3`; **LIVE `codex exec` control pair (`6/6 зачёт` + criterion 3 `незачёт`) AND LIVE Ollama `stackhand-qwen38-27b:q8` + Codex `F03-T03` `node-isolate` verified!** | Multi-VM live stand `e2e`/`system`/`chain` belongs to `E-F04`/`E-F06` |
| `E-F04` | E08, E09, E10 | Next | — | — | — | Uses 6 stand VPSes (`infra/topology.json`) + H07/H13/H14 + U05; check P-E04 (`sandbox.md` RD-002 alignment) |
| `E-F05` | E16, E14 | Not started | — | — | — | Replay & reproducible `runs/<id>/` (uses `U-P3` `stackhand.app.replay` + `metrics`) |
| `E-F06` | E11, E13, E15 | Not started | — | — | — | System suite, 7 chains, baseline admission |
| `E-F07` | E17, E18 | Not started | — | — | — | Two comparable baseline cycles on L40 + release verification |

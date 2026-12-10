# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F04` **COMPLETE** (awaiting Root merge into `main` before starting `E-F05`)
- **Latest `main` merged in `coder-E`:** `a82e588`
- **Latest `group-E-code` commit:** `d63ed44cbf66fb4b79a3be8fa87298606516ca2e` (`d63ed44`)
- **Active Branch (`senior-E`):** `group-E-docs`

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | `F01-T01..T07` PASS incl. live `clean-probe` (`164.92.107.75`) | Zero deferred checks |
| `canon-E-codex-judge` | RD-001 | **Merged (`main@3a059d0`)** | — | `204eaa3` | 10 Group E docs aligned to `codex exec`; `APPROVED` by `canon-reviewer` | Zero cross-group impact |
| `E-F02` | E02, E03, E04 | **Merged (`main@e710eb4`)** | `01d6762` | `b0b361b` | `F02-T01..T13` + E01 regressions PASS | Zero local deferred checks |
| `E-F03` | E05, E06, E12 | **Merged (`main@f9ce38c`)** | `155550f` | `75cfa73` | `F03-T01..T12` PASS; LIVE `codex exec` control pair & LIVE Ollama `node-isolate` verified | Multi-VM stand in `E-F04`/`E-F06` |
| `E-F04` | E08, E09, E10 | **Ready for merge** | `d63ed44` | pending commit | **All 8 acceptance tests (`F04-T01..T08`) PASS** — 85/85 `pytests/eval/`, 556/556 non-SPA repo `pytests/` (`test_u_p4_t01` needs git-ignored `frontend/dist` synced by Root), `ruff check` clean; **ALL 6 stand VPSes + `wg-stand` overlay provisioned & live-verified** (`runs/e08-stand/`, `overall_ok: true`, `clean-probe` untouched, live `bad-ssh`, live NFS roundtrip + `cleanup-diff` 9 -> `restore-diff` 0) | Live Telegraf logger (`F04-T03`) & live H13 installer/rollback (`F04-T04`/`F04-T05`) legs deferred with trigger: Group H `H-P4`/`H-P5`/`H-P6` merges |
| `E-F05` | E16, E14 | Next | — | — | — | Reproducible `runs/<id>/`, cross-cycle comparison, live `info/05` + stand-free replay (uses `U-P3` `replay`/`metrics` + `A-03`/`A-04` + `I-5`!) |
| `E-F06` | E11, E13, E15 | Not started | — | — | — | System suite, 7 chains, baseline admission |
| `E-F07` | E17, E18 | Not started | — | — | — | Two comparable baseline cycles on L40 + release verification |

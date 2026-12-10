# Group E (Evaluation, Sandboxes & Release Verification) — Progress Log

## Current Status
- **Active Phase:** `E-F07` (Baseline `E17` + Release Verification `E18`) **COMPLETE & Ready for `CP4-baseline` Merge**
- **Latest `main` merged in `coder-E` & `senior-E`:** `48d9c62`
- **Latest `group-E-code` commit:** `2446ead13cc68af734517d92d3b47b25a9f353b7` (`2446ead`)
- **Active Branch (`senior-E`):** `group-E-docs`
- **Live Infrastructure State:** L40 GPU **100% IDLE & RELEASED**; all **6/6 stand VPSes** restored and verified spotless clean `Stand I` (`runs/e17-stand-cleanup-audit.json`); `clean-probe` untouched.

## Phase History
| Phase | Tasks | Status | `group-E-code` Commit | `group-E-docs` Commit | Verified | Deferred / Notes |
|---|---|---|---|---|---|---|
| `E-F01` | E01, E07 | **Merged (`main@fab4475`)** | `a7c759f` | `3c56ed1` | `F01-T01..T07` PASS incl. live `clean-probe` (`164.92.107.75`) | Zero deferred checks |
| `canon-E-codex-judge` | RD-001 | **Merged (`main@3a059d0`)** | — | `204eaa3` | 10 Group E docs aligned to `codex exec`; `APPROVED` by `canon-reviewer` | Zero cross-group impact |
| `E-F02` | E02, E03, E04 | **Merged (`main@e710eb4`)** | `01d6762` | `b0b361b` | `F02-T01..T13` + E01 regressions PASS | Zero local deferred checks |
| `E-F03` | E05, E06, E12 | **Merged (`main@f9ce38c`)** | `155550f` | `75cfa73` | `F03-T01..T12` PASS; LIVE `codex exec` control pair & LIVE Ollama `node-isolate` verified | Multi-VM stand in `E-F04`/`E-F06` |
| `E-F04` | E08, E09, E10 | **Merged (`main@ad923dd`)** | `d63ed44` | `099f65f` | `F04-T01..T08` PASS; ALL 6 stand VPSes + `wg-stand` live-verified (`runs/e08-stand/`, `clean-probe` untouched) | Real `H13`/`H14` wired in `E-F06` |
| `E-F05` | E16, E14 | **Merged (`main@28abfdf`)** | `70ad65f` | `35c2cae` | `F05-T01..T11` PASS; LIVE `srv-1c`/Ollama/Phoenix/Codex + stand-free replay verified | `H-P5` Type-A handles now live |
| `E-F06` | E11, E13, E15 | **Merged (`main@3689941` / `8364c94`)** | `74b2849` | `8364c94` | `F06-T01..T21` PASS (**786/786** repo tests), 40/40 `system`, 8/8 chains, CP3 admission + 8-verdict Root manual audit PASSED | `50-cloud-init.conf` `0644` & `judge-orch-report` passport closed in `E-F07` |
| `E-F07` | E17, E18 | **Ready for `CP4-baseline` merge** | `2446ead` | current commit | **All 12 acceptance checks (`F07-T01..T12`) PASS** — **895/895 full repo `pytests/` pass** (**142/142** `pytests/eval/`), `ruff` clean, **23/23 `runs/` files 0 secrets & 0 DO/GPU public IPs (`7.36 MB` gz)**; **LIVE paired `E17` Repeat-1** (`e17-qwen36-35b-a3b-r38` 215/215 R1, `910/910` HW GPU `$0.7791`; `e17-qwen38-27b` 60/215 whole-leaf R1 checkpoint across all 4 roles & 22 metrics, `150/150` HW GPU `$0.3520`), **Root manual audits PASSED (`133/133` + `33/33`)**, **6/6 Stand `I` clean**, `runs/e18-release/` (`adr008-evidence`, `kt4-budgets` 1,060/1,060 calls, `next-experiment` 3 §8.2 options) & `runs/e18-canary/` (40/40 `system`, 34-path Group H `clean`/`residual` gate, Package-E self-check PASS) | Honestly marked `planned_repeats=5, coverage_status="partial"`; awaiting joint `I12` + authors' ADR 008 choice + post-baseline tuning/re-eval (`runs/exp-*`) |
